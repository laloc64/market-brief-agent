import email.message
import io
import json
import smtplib
import socket
import ssl
import urllib.request
import urllib.response
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest
from conftest import API_KEY, BOT_TOKEN, SMTP_PASSWORD, WEBHOOK, assert_no_secrets

from market_brief import channels
from market_brief.channels import ChannelError, Email, Slack, Telegram, configured_channels
from market_brief.cli import main
from market_brief.config import SETTINGS, load_config

TELEGRAM = {"TELEGRAM_BOT_TOKEN": BOT_TOKEN, "TELEGRAM_CHAT_ID": "42"}
URL = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"


def http_error(code):
    body = io.BytesIO(b'{"ok": false, "description": "raw answer"}')
    return HTTPError(URL, code, "raw reason", None, body)


@pytest.fixture
def failing(monkeypatch):
    """Make the Telegram sender raise the given error."""

    def install(error, after=0):
        sent = []

        def sender(*message):
            if len(sent) >= after:
                raise error
            sent.append(message)

        monkeypatch.setattr(channels, "send_telegram", sender)

    return install


def test_no_settings_means_no_channels():
    assert configured_channels(load_config({})) == []


def test_a_half_configured_channel_is_listed_with_its_problem():
    (channel,) = configured_channels(load_config({"TELEGRAM_BOT_TOKEN": BOT_TOKEN}))
    assert channel.problems == ["telegram.chat_id is not set"]


def test_wrong_settings_are_problems_without_showing_them():
    env = {"TELEGRAM_BOT_TOKEN": f"{BOT_TOKEN}/x", "TELEGRAM_CHAT_ID": "42"}
    (problem,) = Telegram(load_config(env)).problems
    assert problem.startswith("telegram.bot_token is not valid: expected")
    assert_no_secrets(problem)


def test_a_long_text_is_sent_in_order_in_several_messages(telegram):
    lines = [f"line {number}" for number in range(1000)]
    Telegram(load_config(TELEGRAM)).send("\n".join(lines))
    assert len(telegram) > 1
    assert {message[:2] for message in telegram} == {(BOT_TOKEN, "42")}
    assert "\n".join(message[2] for message in telegram).splitlines() == lines


def test_telegram_uses_only_its_own_host(monkeypatch):
    requests = []

    def urlopen(request, timeout):
        requests.append(request)
        return io.BytesIO(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    Telegram(load_config(TELEGRAM)).send("hello")
    assert [(request.type, request.host) for request in requests] == [("https", "api.telegram.org")]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (http_error(400), "check the chat id"),
        (http_error(401), "the bot token was refused"),
        (http_error(403), "the bot cannot write to this chat"),
        (http_error(404), "the bot token was refused"),
        (http_error(429), "too many messages"),
        (http_error(502), "api.telegram.org answered HTTP 502"),
        (URLError(f"cannot reach {URL}"), "could not connect"),
        (TimeoutError(URL), "could not connect"),
        (RuntimeError(f"Telegram did not accept {URL}"), "not accepted"),
        (ValueError(f"bad answer from {URL}"), "not accepted"),
    ],
)
def test_a_failure_is_explained_without_secrets_or_raw_answers(failing, error, reason):
    failing(error)
    with pytest.raises(ChannelError, match=reason) as caught:
        Telegram(load_config(TELEGRAM)).send("hello")
    assert "raw" not in str(caught.value)
    assert_no_secrets(str(caught.value))
    # A traceback must not show the original error either.
    assert caught.value.__suppress_context__


def test_a_failure_halfway_says_which_message(failing):
    failing(http_error(429), after=1)
    with pytest.raises(ChannelError, match="message 2 of 2 failed: too many"):
        Telegram(load_config(TELEGRAM)).send("x" * 5000)


def test_the_test_command_sends_one_message(telegram, capsys):
    def forbidden(key):
        raise AssertionError("the test command must not call the Claude API")

    # The missing database proves that the command does not need it.
    env = {**TELEGRAM, "ANTHROPIC_API_KEY": API_KEY, "MARKET_BRIEF_DB": "missing.db"}
    assert main(["test"], env, client_factory=forbidden) == 0
    ((token, chat_id, message),) = telegram
    assert (token, chat_id) == (BOT_TOKEN, "42")
    assert message.startswith("market-brief test message")
    output = capsys.readouterr()
    assert output.out == "✓ Telegram: test message sent\n"
    assert_no_secrets(output.out, output.err, message)


def test_the_test_command_says_which_channel_failed(failing, capsys):
    failing(http_error(401))
    assert main(["test"], TELEGRAM) == 1
    output = capsys.readouterr()
    assert output.out.startswith("✗ Telegram: the bot token was refused")
    assert_no_secrets(output.out, output.err)


def test_the_test_command_does_not_use_a_half_configured_channel(telegram, capsys):
    assert main(["test"], {"TELEGRAM_CHAT_ID": "42"}) == 1
    assert capsys.readouterr().out == "✗ Telegram: telegram.bot_token is not set\n"
    assert telegram == []


def test_the_test_command_needs_a_channel(capsys):
    assert main(["test"], {"ANTHROPIC_API_KEY": API_KEY}) == 2
    assert "no channel is configured: run `market-brief setup`" in capsys.readouterr().err


SLACK = {"SLACK_WEBHOOK_URL": WEBHOOK}
EMAIL = {
    "MARKET_BRIEF_SMTP_HOST": "smtp.example.com",
    "MARKET_BRIEF_SMTP_USER": "me",
    "MARKET_BRIEF_SMTP_PASSWORD": SMTP_PASSWORD,
    "MARKET_BRIEF_EMAIL_FROM": "me@example.com",
    "MARKET_BRIEF_EMAIL_TO": "you@example.org, them@example.net",
}
OTHER_HOST = "https://example.com/stolen"


@pytest.fixture
def https(monkeypatch):
    """Answer HTTPS requests with the given status and record them."""
    requests = []

    def install(code, answer_body=b"raw answer", **headers):
        def https_open(handler, request):
            requests.append(request)
            fields = email.message.Message()
            for name, value in headers.items():
                fields[name] = value
            body = io.BytesIO(answer_body)
            answer = urllib.response.addinfourl(body, fields, request.full_url, code)
            answer.msg = "raw reason"
            return answer

        monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
        return requests

    return install


def test_telegram_gets_a_report_as_html(https):
    requests = https(200, b'{"ok": true}')
    Telegram(load_config(TELEGRAM)).send("**BTC** <1%", lambda converted: True)
    (request,) = requests
    assert (request.full_url, request.method) == (URL, "POST")
    assert json.loads(request.data) == {
        "chat_id": "42",
        "text": "<b>BTC</b> &lt;1%",
        "parse_mode": "HTML",
    }


@pytest.mark.parametrize(
    ("code", "answer", "reason"),
    [
        (200, b'{"ok": false, "description": "raw answer"}', "the message was not accepted"),
        (200, b"raw answer", "the message was not accepted"),
        (302, b"raw answer", "api.telegram.org answered HTTP 302"),
        (400, b"raw answer", "the message was refused: check the chat id"),
        (401, b"raw answer", "the bot token was refused"),
    ],
)
def test_html_failures_are_explained_without_secrets(https, code, answer, reason):
    requests = https(code, answer, Location=OTHER_HOST)
    with pytest.raises(ChannelError, match=reason) as caught:
        Telegram(load_config(TELEGRAM)).send("**BTC**", lambda converted: True)
    assert "raw" not in str(caught.value)
    assert_no_secrets(str(caught.value))
    assert [request.host for request in requests] == ["api.telegram.org"]


def test_slack_gets_a_markdown_block_and_a_plain_summary(https):
    requests = https(200)
    Slack(load_config(SLACK)).send("# Brief <b> & more\n\n| a | b |\n|---|---|\n| 1 | 2 |")
    (request,) = requests
    assert (request.full_url, request.method) == (WEBHOOK, "POST")
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data) == {
        # Slack reads &, < and > as control characters here, but not in the block.
        "text": "Brief &lt;b&gt; &amp; more",
        "blocks": [
            {
                "type": "markdown",
                "text": "# Brief <b> & more\n\n| a | b |\n|---|---|\n| 1 | 2 |",
            }
        ],
    }


def test_slack_waits_between_the_messages_of_a_long_text(slack, monkeypatch):
    pauses = []
    monkeypatch.setattr(channels.time, "sleep", pauses.append)
    text = "\n".join(f"line {number}" for number in range(3000))
    Slack(load_config(SLACK)).send(text)
    parts = [payload["blocks"][0]["text"] for _, payload in slack]
    assert "\n".join(parts) == text
    assert all(len(part) <= 12_000 for part in parts)
    assert pauses == [1] * (len(parts) - 1) != []


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_slack_redirections_are_not_followed(https, code):
    requests = https(code, Location=OTHER_HOST)
    with pytest.raises(ChannelError):
        Slack(load_config(SLACK)).send("hello")
    assert [request.host for request in requests] == ["hooks.slack.com"]


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (302, "there is no such webhook"),
        (307, "hooks.slack.com answered HTTP 307"),
        (400, "the message was refused"),
        (403, "the webhook was refused"),
        (404, "the webhook does not work any more"),
        (410, "the channel is archived"),
        (429, "too many messages"),
        (500, "hooks.slack.com answered HTTP 500"),
    ],
)
def test_slack_failures_are_explained_without_secrets(https, code, reason, capsys):
    https(code)
    assert main(["test"], SLACK) == 1
    output = capsys.readouterr()
    assert output.out.startswith(f"✗ Slack: {reason}")
    assert "raw" not in output.out + output.err
    assert_no_secrets(output.out, output.err)


@pytest.mark.parametrize("error", [URLError(WEBHOOK), TimeoutError(WEBHOOK), OSError(WEBHOOK)])
def test_slack_connection_failures_hide_the_webhook(monkeypatch, error):
    def failing(*request):
        raise error

    monkeypatch.setattr(channels, "post_json", failing)
    with pytest.raises(ChannelError, match="could not connect to hooks.slack.com") as caught:
        Slack(load_config(SLACK)).send("hello")
    assert_no_secrets(str(caught.value))
    assert caught.value.__suppress_context__


def test_a_webhook_of_another_domain_is_never_used(https, capsys):
    requests = https(200)
    env = {"SLACK_WEBHOOK_URL": WEBHOOK.replace("slack.com", "slack.com.example.com")}
    assert main(["test"], env) == 1
    output = capsys.readouterr().out
    assert "✗ Slack: slack.webhook_url is not valid" in output
    assert_no_secrets(output)
    assert requests == []


def test_the_test_command_tries_every_channel(telegram, slack, smtp, capsys):
    assert main(["test"], {**TELEGRAM, **SLACK, **EMAIL}) == 0
    assert capsys.readouterr().out.splitlines() == [
        "✓ Telegram: test message sent",
        "✓ Slack: test message sent",
        "✓ Email: test message sent",
    ]
    assert len(telegram) == len(slack) == len(smtp.mails) == 1


def test_email_is_encrypted_before_the_password_is_sent(smtp):
    Email(load_config(EMAIL)).send("# Brief: today\n\nBTC pays 10.95%, más o menos.")
    assert smtp.steps == [
        ("connect", "plain", "smtp.example.com", 587),
        ("starttls",),
        ("login", "me", SMTP_PASSWORD),
        ("send",),
        ("quit",),
    ]
    (mail,) = smtp.mails
    assert mail["Subject"] == "Brief: today"
    assert mail["From"] == "me@example.com"
    assert mail["To"] == "you@example.org, them@example.net"
    assert mail.get_content() == "# Brief: today\n\nBTC pays 10.95%, más o menos.\n"


def test_port_465_is_encrypted_from_the_start(smtp):
    Email(load_config({**EMAIL, "MARKET_BRIEF_SMTP_PORT": "465"})).send("hello")
    assert [step[0] for step in smtp.steps] == ["connect", "login", "send", "quit"]
    assert smtp.steps[0] == ("connect", "tls", "smtp.example.com", 465)


@pytest.mark.parametrize("port", ["587", "465"])
def test_the_certificate_of_the_server_is_checked(smtp, port):
    Email(load_config({**EMAIL, "MARKET_BRIEF_SMTP_PORT": port})).send("hello")
    context = smtp.options["context"]
    assert context.check_hostname is True
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert smtp.options["timeout"]


def test_the_name_of_this_computer_is_not_sent(smtp, monkeypatch):
    monkeypatch.setattr(socket, "getfqdn", lambda *name: "my-laptop.home")
    monkeypatch.setattr(socket, "gethostname", lambda: "my-laptop")
    Email(load_config(EMAIL)).send("hello")
    assert smtp.options["local_hostname"] == "localhost"
    assert smtp.mails[0]["Message-ID"].endswith("@example.com>")
    assert "my-laptop" not in smtp.mails[0].as_string()


def test_a_long_report_is_one_email(smtp):
    text = "\n".join(f"line {number}" for number in range(5000))
    Email(load_config(EMAIL)).send(text)
    assert smtp.mails[0].get_content().splitlines() == text.splitlines()


@pytest.mark.parametrize(
    ("step", "error", "reason"),
    [
        ("starttls", smtplib.SMTPNotSupportedError("raw"), "no encryption or sign-in"),
        ("starttls", ssl.SSLCertVerificationError("raw"), "certificate of smtp.example.com"),
        ("connect", ssl.SSLError("raw"), "could not be encrypted"),
        ("connect", ConnectionRefusedError("raw"), "could not connect to smtp.example.com"),
        ("connect", socket.gaierror("raw"), "could not connect to smtp.example.com"),
        ("connect", TimeoutError("raw"), "could not connect to smtp.example.com"),
        ("connect", smtplib.SMTPConnectError(421, b"raw"), "the server refused the message"),
        (
            "login",
            smtplib.SMTPAuthenticationError(535, f"raw {SMTP_PASSWORD}".encode()),
            "the server refused the user or the password",
        ),
        ("login", smtplib.SMTPServerDisconnected("raw"), "closed the connection"),
        ("send", smtplib.SMTPSenderRefused(550, b"raw", "me"), "refused the sender"),
        ("send", smtplib.SMTPRecipientsRefused({"raw": (550, b"raw")}), "recipients"),
        ("send", smtplib.SMTPDataError(554, b"raw"), "refused the message"),
        ("send", ValueError(f"raw {SMTP_PASSWORD}"), "not accepted"),
    ],
)
def test_email_failures_are_explained_without_secrets(smtp, capsys, step, error, reason):
    smtp.fails[step] = error
    assert main(["test"], EMAIL) == 1
    output = capsys.readouterr()
    assert output.out.startswith("✗ Email: ")
    assert reason in output.out
    assert "raw" not in output.out + output.err
    assert_no_secrets(output.out, output.err)
    if step in ("connect", "starttls"):
        assert "login" not in [name for name, *_ in smtp.steps]


def test_one_refused_recipient_is_a_failure(smtp):
    smtp.refused = {"them@example.net": (550, b"raw")}
    with pytest.raises(ChannelError, match="refused one or more recipients"):
        Email(load_config(EMAIL)).send("hello")


def test_an_empty_copy_of_the_example_configures_nothing():
    example = Path(__file__).parents[1] / ".env.example"
    lines = example.read_text(encoding="utf-8").splitlines()
    env = dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))
    assert {setting.env for setting in SETTINGS.values()} == set(env)
    assert configured_channels(load_config(env)) == []
