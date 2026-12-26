"""``market-brief run --send``: what reaches the channels in every outcome."""

import anthropic
import httpx2
import pytest
from conftest import (
    API_KEY,
    BOT_TOKEN,
    NOW,
    WEBHOOK,
    FakeClient,
    assert_no_secrets,
    reply,
    text,
    tool_use,
)

from market_brief import channels, cli
from market_brief.channels import Channel, Telegram

GOOD = "# Brief\n\nBTC on binanceusdm pays 10.95% with $5,120,000,000 of open interest."
BAD = "# Brief\n\nBTC pays 10.95% and ETH pays 77.7%."
ENV = {
    "ANTHROPIC_API_KEY": API_KEY,
    "TELEGRAM_BOT_TOKEN": BOT_TOKEN,
    "TELEGRAM_CHAT_ID": "42",
}
REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


class Broken(Channel):
    """A second channel, which never works."""

    name = "Broken"
    section = "telegram"
    limit = 4000

    def _send_message(self, message):
        raise RuntimeError(f"raw details {BOT_TOKEN}")

    def _reason(self, exc):
        return "out of order"


class Incomplete(Broken):
    name = "Incomplete"
    problems = ("incomplete.setting is not set",)


@pytest.fixture
def send(tmp_path, db_path, telegram, monkeypatch, capsys):
    """Run ``run --send`` in an empty folder. Every output is checked for secrets."""
    monkeypatch.chdir(tmp_path)

    def command(client=None, *options, env=ENV, db=db_path):
        argv = ["run", "--send", "--db", str(db), *options]
        code = cli.main(argv, env, lambda key: client, now=NOW)
        command.messages = [message for _, _, message in telegram]
        output = capsys.readouterr()
        command.out, command.err = output.out, output.err
        assert_no_secrets(output.out, output.err, *command.messages)
        assert "Traceback" not in output.err
        return code

    return command


def writes(report):
    return FakeClient(
        reply("tool_use", tool_use("get_latest_snapshot", {})), reply("end_turn", text(report))
    )


def test_a_verified_report_is_sent(send, telegram):
    assert send(writes(GOOD)) == 0
    assert [message[:2] for message in telegram] == [(BOT_TOKEN, "42")]
    assert send.messages[0].startswith(GOOD)
    assert send.messages[0].endswith("Verified figures: 2/2")
    assert "✓ Telegram: report sent" in send.out


def test_every_configured_channel_gets_the_report(send, slack):
    assert send(writes(GOOD), env={**ENV, "SLACK_WEBHOOK_URL": WEBHOOK}) == 0
    ((url, payload),) = slack
    assert url == WEBHOOK
    assert payload["blocks"][0]["text"] == send.messages[0]
    assert "✓ Telegram: report sent\n✓ Slack: report sent\n" in send.out


def test_no_channel_gets_an_unverified_report(send, slack):
    assert send(writes(BAD), env={**ENV, "SLACK_WEBHOOK_URL": WEBHOOK}) == 1
    ((_, payload),) = slack
    assert payload["text"] == "market-brief: 2026-12-10 failed verification"
    assert payload["blocks"][0]["text"] == send.messages[0]
    assert "77.7" not in str(payload) and "10.95" not in str(payload)


def test_an_offline_report_can_be_sent_without_a_key(send):
    env = {key: value for key, value in ENV.items() if key != "ANTHROPIC_API_KEY"}
    assert send(None, "--offline", env=env) == 0
    assert "Verified figures: " in send.messages[-1]


def test_an_unverified_report_is_replaced_by_a_notice(send, tmp_path):
    assert send(writes(BAD)) == 1
    (notice,) = send.messages
    assert notice.startswith("market-brief: 2026-12-10 failed verification")
    assert "1 of 2 figures" in notice
    # Nothing of the report leaves the computer, not even the figures that were right.
    assert "77.7" not in notice and "10.95" not in notice and "BTC" not in notice
    assert "77.7%" in send.err
    assert "report sent" not in send.out
    assert (tmp_path / "reports" / "2026-12-10.unverified.md").exists()


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            anthropic.APIConnectionError(message=f"raw {API_KEY}", request=REQUEST),
            "could not connect to the Claude API",
        ),
        (
            anthropic.AuthenticationError(
                f"raw {API_KEY}", response=httpx2.Response(401, request=REQUEST), body=None
            ),
            "the Claude API rejected the API key",
        ),
        (RuntimeError(f"raw {API_KEY}"), "an unexpected error"),
    ],
    ids=["connection", "key", "bug"],
)
def test_an_api_failure_sends_a_short_notice(send, tmp_path, error, reason):
    assert send(FakeClient(error)) == 1
    (notice,) = send.messages
    assert notice.startswith("market-brief: there is no report for 2026-12-10")
    assert f"Reason: {reason}." in notice
    assert "raw" not in notice + send.out + send.err
    assert not (tmp_path / "reports").exists()


def test_a_missing_database_sends_a_notice_without_its_path(send, tmp_path):
    assert send(writes(GOOD), db=tmp_path / "missing.db") == 1
    (notice,) = send.messages
    assert "Reason: the database could not be read." in notice
    assert str(tmp_path) not in notice
    assert "missing.db" in send.err


def test_a_report_that_cannot_be_saved_sends_a_notice(send, tmp_path):
    (tmp_path / "reports").write_text("a file where the folder should be", encoding="utf-8")
    assert send(writes(GOOD)) == 1
    (notice,) = send.messages
    assert "Reason: a file could not be read or written." in notice
    assert str(tmp_path) not in notice


def test_a_missing_key_sends_a_notice(send):
    env = {key: value for key, value in ENV.items() if key != "ANTHROPIC_API_KEY"}
    assert send(env=env) == 2
    (notice,) = send.messages
    assert "Reason: there is no Claude API key." in notice


def test_a_failing_channel_does_not_stop_the_others(send, monkeypatch):
    monkeypatch.setattr(channels, "CHANNELS", (Broken, Incomplete, Telegram))
    assert send(writes(GOOD)) == 1
    assert send.messages[0].startswith(GOOD)
    assert send.out.splitlines()[1:] == [
        "✗ Broken: out of order",
        "✗ Incomplete: incomplete.setting is not set",
        "✓ Telegram: report sent",
    ]


def test_a_failing_channel_does_not_hide_the_original_problem(send, monkeypatch):
    monkeypatch.setattr(channels, "CHANNELS", (Broken,))
    assert send(writes(BAD)) == 1
    assert "✗ Broken: out of order" in send.out
    assert "77.7%" in send.err


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "no channel is configured"),
        ({"TELEGRAM_CHAT_ID": "42"}, "telegram.bot_token is not set"),
    ],
)
def test_without_a_working_channel_it_stops_before_using_the_api(send, env, message):
    client = writes(GOOD)
    assert send(client, env={"ANTHROPIC_API_KEY": API_KEY, **env}) == 2
    assert message in send.err
    assert client.requests == []


def test_send_already_includes_telegram(send):
    with pytest.raises(SystemExit) as error:
        send(None, "--telegram")
    assert error.value.code == 2


def test_without_send_nothing_leaves_the_computer(send, db_path, telegram, capsys):
    for client in (writes(GOOD), writes(BAD), FakeClient(RuntimeError(API_KEY))):
        cli.main(["run", "--db", str(db_path)], ENV, lambda key, client=client: client, now=NOW)
    output = capsys.readouterr()
    assert telegram == []
    assert "error: unexpected error (RuntimeError)" in output.err
    assert_no_secrets(output.out, output.err)
