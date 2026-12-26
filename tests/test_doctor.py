import hashlib
import sqlite3
from datetime import timedelta

import pytest
from conftest import API_KEY, BOT_TOKEN, NOW, SMTP_PASSWORD, WEBHOOK, assert_no_secrets
from funding_scanner.storage import SnapshotStore

from market_brief.cli import main
from market_brief.config import config_path, save_file


@pytest.fixture
def settings(db_path):
    return {
        "db": str(db_path),
        "anthropic_api_key": API_KEY,
        "model": "claude-saved",
        "telegram.bot_token": BOT_TOKEN,
        "telegram.chat_id": "42",
    }


@pytest.fixture
def doctor(tmp_path, capsys):
    """Save the settings, run the command and return its exit code and output."""
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}

    def command(settings=None, now=NOW, **variables):
        if settings is not None:
            save_file(command.path, settings)
        code = main(["doctor"], {**env, **variables}, now=now)
        output = capsys.readouterr()
        assert output.err == ""
        assert_no_secrets(output.out)
        return code, output.out

    command.path = config_path(env)
    return command


def line(output, name):
    """The line of one check, followed by its fix if it has one."""
    lines = output.splitlines()
    start = next(number for number, text in enumerate(lines) if text[2:].startswith(f"{name}: "))
    return "\n".join(
        text for text in lines[start : start + 2] if text.strip() and text[0] in "✓⚠✗ "
    )


def test_a_good_setup_passes_every_check(doctor, settings, db_path):
    code, output = doctor(settings)
    assert code == 0
    assert output.splitlines() == [
        f"✓ Configuration: {doctor.path}",
        "✓ Permissions: only you can read the file",
        f"✓ Database: {db_path}, 36 readings, the last one 0.00 hours ago",
        "✓ Hash chain: intact",
        "✓ Claude API key: sk-...WXYZ, from config.toml (not tried: that would use the API)",
        "✓ Model: claude-saved, from config.toml",
        "✓ Telegram: settings complete, from config.toml (`market-brief test` sends a message)",
        "",
        "Everything looks good.",
    ]


def test_it_works_with_only_environment_variables(doctor, db_path):
    code, output = doctor(MARKET_BRIEF_DB=str(db_path), ANTHROPIC_API_KEY=API_KEY)
    assert code == 0
    assert "✓ Configuration: no file, using environment variables and defaults" in output
    assert "Permissions" not in output
    assert "sk-...WXYZ, from the environment" in output
    assert "✓ Model: claude-sonnet-5-6, the default" in output
    assert "✓ Channels: none configured" in output


@pytest.mark.parametrize(
    ("file_mode", "folder_mode", "fixes"),
    [
        (0o644, 0o700, ["chmod 600"]),
        (0o600, 0o755, ["chmod 700"]),
        (0o640, 0o750, ["chmod 700", "chmod 600"]),
    ],
)
def test_open_permissions_are_a_problem(doctor, settings, file_mode, folder_mode, fixes):
    save_file(doctor.path, settings)
    doctor.path.chmod(file_mode)
    doctor.path.parent.chmod(folder_mode)
    code, output = doctor()
    assert code == 1
    found = line(output, "Permissions")
    assert found.startswith("✗")
    assert [part.rsplit(" ", 1)[0] for part in found.split("fix it: ")[1].split(" && ")] == fixes
    assert "1 problem found." in output


def test_a_broken_file_stops_the_other_checks(doctor):
    doctor.path.parent.mkdir(parents=True)
    doctor.path.write_text(f'anthropic_api_key = "{API_KEY}\n', encoding="utf-8")
    doctor.path.chmod(0o644)
    code, output = doctor()
    assert code == 1
    assert "✗ Configuration" in output and "not valid TOML (line 1)" in output
    assert "✗ Permissions" in output
    assert "the other checks need it" in output
    assert "2 problems found." in output
    assert "Database" not in output


def test_a_missing_database_is_a_problem(doctor, settings, tmp_path):
    missing = tmp_path / "missing.db"
    code, output = doctor({**settings, "db": str(missing)})
    assert code == 1
    assert f"✗ Database: cannot open {missing}" in line(output, "Database")
    assert "market-brief setup" in line(output, "Database")
    assert "Hash chain" not in output
    assert not missing.exists()


def test_a_file_that_is_not_a_database_is_a_problem(doctor, settings, tmp_path):
    other = tmp_path / "notes.txt"
    other.write_text("some notes that are not a database", encoding="utf-8")
    code, output = doctor({**settings, "db": str(other)})
    assert code == 1
    assert "is not a funding-scanner database" in line(output, "Database")


def test_an_empty_database_is_a_problem(doctor, settings, tmp_path):
    empty = tmp_path / "empty.db"
    SnapshotStore(empty).close()
    code, output = doctor({**settings, "db": str(empty)})
    assert code == 1
    assert "has no readings" in line(output, "Database")
    assert "funding-scanner scan" in line(output, "Database")


@pytest.mark.parametrize(
    ("hours", "mark", "summary"),
    [
        (2, "✓", "Everything looks good."),
        (3, "⚠", "1 warning found."),
        (24, "⚠", "1 warning found."),
        (25, "✗", "1 problem found."),
    ],
)
def test_late_data_is_a_warning_and_old_data_a_problem(doctor, settings, hours, mark, summary):
    code, output = doctor(settings, now=NOW + timedelta(hours=hours))
    assert code == (mark == "✗")
    assert output.splitlines()[-1] == summary
    found = line(output, "Database")
    assert found.startswith(f"{mark} Database: ")
    assert f"the last one {hours}.00 hours ago" in found
    assert ("funding-scanner is still running" in found) == (mark != "✓")


def test_problems_and_warnings_are_counted_apart(doctor, settings):
    code, output = doctor({**settings, "model": "a b"}, now=NOW + timedelta(hours=3))
    assert code == 1
    assert output.splitlines()[-1] == "1 problem and 1 warning found."


def test_a_broken_hash_chain_is_a_problem(doctor, settings, db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE snapshots SET mark_price = '1' WHERE id = 5")
    conn.close()
    code, output = doctor(settings)
    assert code == 1
    assert "✓ Database" in output
    assert "✗ Hash chain: broken at row 5" in line(output, "Hash chain")


def test_a_damaged_database_is_a_problem(doctor, settings, db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE snapshots SET fetched_at = 'zzz' WHERE id = 5")
    conn.close()
    code, output = doctor(settings)
    assert code == 1
    assert "could not be read" in line(output, "Database")


def test_the_database_is_not_modified(doctor, settings, db_path):
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()
    doctor(settings)
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before
    assert [item.name for item in db_path.parent.glob("funding.db*")] == ["funding.db"]


def test_a_missing_key_is_a_problem(doctor, settings):
    code, output = doctor({**settings, "anthropic_api_key": ""})
    assert code == 1
    assert "✗ Claude API key: not set" in output
    assert "set ANTHROPIC_API_KEY" in line(output, "Claude API key")


def test_a_wrong_variable_is_named_because_setup_cannot_fix_it(doctor, settings):
    code, output = doctor(settings, ANTHROPIC_API_KEY=f"key {API_KEY}", MARKET_BRIEF_MODEL="a b")
    assert code == 1
    assert "✗ Claude API key: not valid: expected" in output
    assert "check ANTHROPIC_API_KEY (the environment wins" in line(output, "Claude API key")
    assert "check MARKET_BRIEF_MODEL" in line(output, "Model")
    assert "2 problems found." in output


def test_an_incomplete_channel_is_a_problem(doctor, settings):
    code, output = doctor({**settings, "telegram.chat_id": ""})
    assert code == 1
    assert "✗ Telegram: telegram.chat_id is not set" in output
    assert "market-brief setup" in line(output, "Telegram")


def test_mixed_sources_are_shown(doctor, settings):
    # A token from one bot and a chat of another is easy to miss otherwise.
    code, output = doctor(settings, TELEGRAM_BOT_TOKEN=BOT_TOKEN)
    assert code == 0
    assert "telegram.bot_token from the environment, telegram.chat_id from config.toml" in output


def test_slack_is_checked(doctor, settings):
    code, output = doctor({**settings, "slack.webhook_url": WEBHOOK})
    assert code == 0
    assert "✓ Slack: settings complete, from config.toml" in output


def test_email_is_checked(doctor, settings):
    email = {
        "email.host": "smtp.example.com",
        "email.user": "me",
        "email.password": SMTP_PASSWORD,
        "email.from": "me@example.com",
    }
    code, output = doctor({**settings, **email, "email.to": "you@example.org"})
    assert code == 0
    assert "✓ Email: settings complete, from config.toml" in output
    code, output = doctor({**settings, **email})
    assert code == 1
    assert "✗ Email: email.to is not set" in output


@pytest.mark.parametrize("domain", ["example.com", "hooks.slack.com.example.com", "slack.com"])
def test_a_webhook_of_another_domain_is_a_problem(doctor, settings, domain):
    webhook = WEBHOOK.replace("hooks.slack.com", domain)
    code, output = doctor({**settings, "slack.webhook_url": webhook})
    assert code == 1
    found = line(output, "Slack")
    assert "✗ Slack: slack.webhook_url is not valid" in found
    assert 'starts with "https://hooks.slack.com/"' in found


def test_nothing_is_sent(doctor, settings, telegram, slack, smtp):
    doctor({**settings, "slack.webhook_url": WEBHOOK})
    assert telegram == slack == smtp.steps == []
