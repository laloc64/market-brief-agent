import email.message
import io
import json
import urllib.request
import urllib.response
from urllib.error import HTTPError, URLError

import pytest
from conftest import API_KEY, BOT_TOKEN, WEBHOOK, assert_no_secrets

from market_brief import channels
from market_brief.channels import ChannelError, Slack, Telegram, configured_channels
from market_brief.cli import main
from market_brief.config import load_config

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
OTHER_HOST = "https://example.com/stolen"


@pytest.fixture
def https(monkeypatch):
    """Answer HTTPS requests with the given status and record them."""
    requests = []

    def install(code, **headers):
        def https_open(handler, request):
            requests.append(request)
            fields = email.message.Message()
            for name, value in headers.items():
                fields[name] = value
            body = io.BytesIO(b"raw answer")
            answer = urllib.response.addinfourl(body, fields, request.full_url, code)
            answer.msg = "raw reason"
            return answer

        monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
        return requests

    return install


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


def test_the_test_command_tries_every_channel(telegram, slack, capsys):
    assert main(["test"], {**TELEGRAM, **SLACK}) == 0
    assert capsys.readouterr().out.splitlines() == [
        "✓ Telegram: test message sent",
        "✓ Slack: test message sent",
    ]
    assert len(telegram) == len(slack) == 1
