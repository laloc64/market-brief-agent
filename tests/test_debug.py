import io
import logging
import sqlite3
import sys
from urllib.parse import quote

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
from market_brief.config import config_path, save_file

ENV = {
    "ANTHROPIC_API_KEY": API_KEY,
    "TELEGRAM_BOT_TOKEN": BOT_TOKEN,
    "TELEGRAM_CHAT_ID": "42",
}
URL = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
GOOD = "# Brief\n\nBTC on binanceusdm pays 10.95%."


class Screen(io.StringIO):
    """Standard error when it is a terminal."""

    def isatty(self):
        return True


@pytest.fixture
def command(tmp_path, db_path, telegram, monkeypatch, capsys):
    """Run a command in a terminal. Every output is checked for secrets."""
    monkeypatch.chdir(tmp_path)

    def execute(*argv, env=ENV, client=None, screen=None, db=db_path):
        screen = Screen() if screen is None else screen
        monkeypatch.setattr(sys, "stderr", screen)
        env = {"MARKET_BRIEF_DB": str(db), **env}
        execute.code = cli.main(argv, env, lambda key: client, now=NOW)
        execute.err = screen.getvalue()
        execute.out = capsys.readouterr().out
        execute.messages = [message for _, _, message in telegram]
        assert_no_secrets(execute.out, execute.err, *execute.messages)
        return execute.err

    return execute


def api_failure():
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(401, request=request)
    message = f"original answer about {API_KEY}"
    return FakeClient(anthropic.AuthenticationError(message, response=response, body=None))


def test_the_traceback_shows_the_original_error_without_secrets(command):
    screen = command("run", "--debug", client=api_failure())
    assert command.code == 1
    assert screen.count("Traceback (most recent call last)") == 2
    assert "AuthenticationError: original answer about [secret]" in screen
    assert "While handling that error:" in screen
    assert "AgentError: the Claude API rejected the API key" in screen
    # The normal message is still the last line.
    assert screen.splitlines()[-1] == "error: the Claude API rejected the API key"


def test_without_debug_there_is_no_traceback(command):
    screen = command("run", client=api_failure())
    assert screen == "error: the Claude API rejected the API key\n"


def test_the_traceback_never_reaches_a_notice(command):
    screen = command("run", "--send", "--debug", client=api_failure())
    assert "Traceback" in screen
    (notice,) = command.messages
    assert "there is no report" in notice
    for word in ("Traceback", "original answer", "AgentError", ".py"):
        assert word not in notice + command.out


def test_outside_a_terminal_only_a_note_is_printed(command):
    screen = command("run", "--debug", client=api_failure(), screen=io.StringIO())
    assert screen.splitlines() == [
        "note: --debug shows tracebacks only in a terminal",
        "error: the Claude API rejected the API key",
    ]


def test_an_unexpected_error_can_be_traced(command):
    screen = command("run", "--debug", client=FakeClient(ZeroDivisionError("a bug")))
    assert "ZeroDivisionError: a bug" in screen
    assert "unexpected error (ZeroDivisionError)" in screen.splitlines()[-1]


def test_a_channel_error_can_be_traced(command, monkeypatch):
    def failing(*message):
        raise OSError(f"{URL} or {quote(URL, safe='')} failed")

    monkeypatch.setattr(channels, "send_telegram", failing)
    screen = command("test", "--debug")
    assert command.code == 1
    assert "OSError: https://api.telegram.org/bot[secret]/sendMessage" in screen
    assert "Traceback" not in command.out


def test_the_path_of_a_webhook_is_hidden_too(command, monkeypatch):
    def failing(*request):
        path = WEBHOOK.removeprefix("https://hooks.slack.com")
        raise ValueError(f"bad request line POST {path}, from {WEBHOOK!r}")

    monkeypatch.setattr(channels, "post_json", failing)
    screen = command("test", "--debug", env={"SLACK_WEBHOOK_URL": WEBHOOK})
    assert "bad request line POST [secret], from '[secret]'" in screen


def test_a_tool_that_cannot_read_the_data_can_be_traced(command, db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE snapshots SET funding_rate = 'oops' WHERE id = 36")
    conn.close()
    client = FakeClient(
        reply("tool_use", tool_use("get_latest_snapshot", {})),
        reply("tool_use", tool_use("get_data_health", {})),
        reply("end_turn", text("# Brief\n\nThe data could not be read.")),
    )
    screen = command("run", "--debug", client=client)
    assert "get_latest_snapshot could not read the data" in screen
    assert "InvalidOperation" in screen


def test_doctor_can_trace_a_database_error(command, tmp_path):
    screen = command("doctor", "--debug", db=tmp_path / "missing.db")
    assert "sqlite3.OperationalError: unable to open database file" in screen
    assert "✗ Database" in command.out


def test_doctor_can_trace_a_broken_file_without_quoting_it(command, tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    path = config_path(env)
    path.parent.mkdir()
    path.write_text(f'anthropic_api_key = "{API_KEY}\n', encoding="utf-8")
    screen = command("doctor", "--debug", env=env)
    assert "TOMLDecodeError" in screen


def test_secrets_of_the_file_are_hidden_too(command, tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    save_file(config_path(env), {"anthropic_api_key": API_KEY})
    screen = command("run", "--debug", env=env, client=api_failure())
    assert "original answer about [secret]" in screen


def test_debug_leaves_no_handler_behind(command):
    logger = logging.getLogger("market_brief")
    before = (list(logger.handlers), logger.level)
    command("run", "--debug", client=api_failure())
    assert (list(logger.handlers), logger.level) == before


@pytest.mark.parametrize("name", ["setup", "tools"])
def test_the_other_commands_do_not_have_the_option(name):
    with pytest.raises(SystemExit):
        cli.main([name, "--debug"], {})
