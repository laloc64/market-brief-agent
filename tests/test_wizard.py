import getpass
import hashlib
import stat
import warnings

import pytest
from conftest import API_KEY, BOT_TOKEN, SMTP_PASSWORD, WEBHOOK, assert_no_secrets

from market_brief.cli import main
from market_brief.config import ConfigError, config_path, read_file, save_file
from market_brief.wizard import ask_hidden, run_setup

OTHER_KEY = "sk-test-another-made-up-key-5678"


def answers(db="", key="", model="", telegram=("",), slack=("",), email=("",), save="y"):
    """What the user types, in order. An empty answer accepts the value in brackets."""
    return [str(db), key, model, *telegram, *slack, *email, save]


TELEGRAM = ("y", BOT_TOKEN, "42")
SLACK = ("y", WEBHOOK)
EMAIL = ("y", "smtp.example.com", "465", "me@example.com", SMTP_PASSWORD, "", "you@example.org")


class Terminal:
    """Plays back typed answers and records the questions, visible and hidden."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.visible = []
        self.hidden = []

    def _next(self):
        answer = self.answers.pop(0)
        if isinstance(answer, type):
            raise answer
        return answer

    def ask(self, prompt):
        self.visible.append(prompt)
        return self._next()

    def ask_secret(self, prompt):
        self.hidden.append(prompt)
        return self._next()


@pytest.fixture
def setup(tmp_path, capsys):
    """Run the wizard with the given answers, checking that no output shows a secret."""
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}

    def command(typed, extra_env=None):
        terminal = Terminal(typed)
        command.code = run_setup({**env, **(extra_env or {})}, terminal.ask, terminal.ask_secret)
        assert terminal.answers == []
        command.terminal = terminal
        output = capsys.readouterr()
        assert_no_secrets(output.out, output.err, *terminal.visible, *terminal.hidden)
        return output.out

    command.path = config_path(env)
    return command


def test_every_answer_is_saved(setup, db_path):
    output = setup(answers(db_path, API_KEY, "claude-other", TELEGRAM, SLACK, EMAIL))
    assert setup.code == 0
    assert read_file(setup.path) == {
        "db": str(db_path),
        "anthropic_api_key": API_KEY,
        "model": "claude-other",
        "telegram.bot_token": BOT_TOKEN,
        "telegram.chat_id": "42",
        "slack.webhook_url": WEBHOOK,
        "email.host": "smtp.example.com",
        "email.port": "465",
        "email.user": "me@example.com",
        "email.password": SMTP_PASSWORD,
        "email.from": "me@example.com",
        "email.to": "you@example.org",
    }
    assert stat.S_IMODE(setup.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(setup.path.parent.stat().st_mode) == 0o700
    assert "sk-...WXYZ" in output
    assert "...QRST" in output
    assert "...KLMN" in output
    assert "Next: market-brief test" in output


def test_secrets_are_asked_with_hidden_input(setup, db_path):
    setup(answers(db_path, API_KEY, telegram=TELEGRAM, slack=SLACK, email=EMAIL))
    assert [prompt.split(" (")[0].strip() for prompt in setup.terminal.hidden] == [
        "Claude API key",
        "Bot token",
        "Incoming webhook URL",
        "App password",
    ]


def test_everything_but_the_database_is_optional(setup, db_path):
    output = setup(answers(db_path, save=""))
    assert read_file(setup.path) == {"db": str(db_path), "model": "claude-sonnet-5-6"}
    assert "not set" in output
    assert "Next: market-brief run" in output


def test_the_default_database_is_the_sibling_folder(setup, db_path, tmp_path, monkeypatch):
    sibling = tmp_path / "funding-scanner"
    sibling.mkdir()
    db_path.rename(sibling / "funding.db")
    (tmp_path / "market-brief-agent").mkdir()
    monkeypatch.chdir(tmp_path / "market-brief-agent")
    setup(answers())
    # The full path is saved, so the command works from any folder.
    assert read_file(setup.path)["db"] == str(sibling / "funding.db")


def test_a_wrong_database_is_asked_again(setup, db_path, tmp_path):
    other = tmp_path / "notes.txt"
    other.write_text("not a database, just some notes", encoding="utf-8")
    missing = tmp_path / "missing.db"
    output = setup([str(missing), str(other), *answers(db_path)])
    assert f"cannot open {missing}" in output
    assert f"{other} is not a funding-scanner database" in output
    assert not missing.exists()
    assert read_file(setup.path)["db"] == str(db_path)


def test_the_database_is_not_modified(setup, db_path):
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()
    setup(answers(db_path))
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before
    assert [item.name for item in db_path.parent.glob("funding.db*")] == ["funding.db"]


def test_wrong_values_are_asked_again_without_showing_them(setup, db_path):
    output = setup(
        [
            *(str(db_path), f" {BOT_TOKEN}", API_KEY, "two words", "claude-x"),
            *("maybe", "y", API_KEY, BOT_TOKEN, "my chat", "42"),
            *("y", WEBHOOK.replace("slack", "example"), WEBHOOK, "n", "y"),
        ]
    )
    assert output.count("Not valid: expected") == 5
    assert 'which starts with "https://hooks.slack.com/"' in output
    assert "Answer y or n" in output
    assert read_file(setup.path)["telegram.bot_token"] == BOT_TOKEN
    assert read_file(setup.path)["slack.webhook_url"] == WEBHOOK


def test_enter_keeps_what_was_saved(setup, db_path):
    setup(answers(db_path, API_KEY, "claude-x", TELEGRAM, SLACK, EMAIL))
    before = read_file(setup.path)
    setup(answers(telegram=("", "", ""), slack=("", ""), email=("",) * 7))
    assert read_file(setup.path) == before
    assert "[sk-...WXYZ]" in setup.terminal.hidden[0]


def test_the_user_is_suggested_as_the_sender_only_if_it_is_an_address(setup, db_path):
    setup(answers(db_path, email=EMAIL))
    assert "  Sender address [me@example.com]: " in setup.terminal.visible
    setup(answers(email=("y", "", "", "me", "", "other@example.com", "")))
    assert read_file(setup.path)["email.from"] == "other@example.com"
    # What was saved goes first.
    setup(answers(email=("", "", "", "me@example.com", "", "", "")))
    assert read_file(setup.path)["email.from"] == "other@example.com"


def test_a_saved_key_and_channel_can_be_removed(setup, db_path):
    setup(answers(db_path, API_KEY, "claude-x", TELEGRAM, SLACK, EMAIL))
    setup(answers(key="-", telegram="n", slack="n", email="n"))
    assert read_file(setup.path) == {"db": str(db_path), "model": "claude-x"}


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, EOFError, "n"])
def test_leaving_before_the_end_saves_nothing(setup, db_path, interruption):
    save_file(setup.path, {"anthropic_api_key": API_KEY})
    output = setup(answers(db_path, OTHER_KEY, save=interruption))
    assert setup.code == 1
    assert "Nothing was saved" in output
    assert OTHER_KEY not in output
    assert read_file(setup.path) == {"anthropic_api_key": API_KEY}


def test_environment_variables_are_mentioned_but_not_saved(setup, db_path):
    output = setup(answers(db_path), extra_env={"ANTHROPIC_API_KEY": API_KEY})
    assert "ANTHROPIC_API_KEY is set in this terminal and is used instead" in output
    assert "anthropic_api_key" not in read_file(setup.path)


def test_input_that_cannot_be_hidden_is_refused(monkeypatch):
    def visible(prompt):
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=2)
        raise AssertionError("must stop before reading")

    monkeypatch.setattr(getpass, "getpass", visible)
    with pytest.raises(ConfigError, match="cannot hide"):
        ask_hidden("Key: ")


def test_setup_needs_a_terminal(capsys):
    assert main(["setup"], env={}) == 2
    assert "interactive terminal" in capsys.readouterr().err


def test_setup_reports_a_broken_file(tmp_path, monkeypatch, capsys):
    path = tmp_path / "market-brief" / "config.toml"
    path.parent.mkdir()
    path.write_text(f'anthropic_api_key = "{API_KEY}\n', encoding="utf-8")
    monkeypatch.setattr("market_brief.cli.is_interactive", lambda: True)
    assert main(["setup"], env={"XDG_CONFIG_HOME": str(tmp_path)}) == 2
    output = capsys.readouterr()
    assert "not valid TOML (line 1)" in output.err
    assert_no_secrets(output.out, output.err)
