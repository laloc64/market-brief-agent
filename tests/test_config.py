import stat
import tomllib

import pytest
from conftest import API_KEY, BOT_TOKEN, SMTP_PASSWORD, WEBHOOK, assert_no_secrets

from market_brief import config as config_module
from market_brief.config import (
    SETTINGS,
    ConfigError,
    config_path,
    load_config,
    mask,
    problem,
    read_file,
    save_file,
    shown,
)

SAVED = {
    "db": "/data/funding.db",
    "anthropic_api_key": API_KEY,
    "model": "claude-saved",
    "telegram.bot_token": BOT_TOKEN,
    "telegram.chat_id": "-100123",
    "slack.webhook_url": WEBHOOK,
    "email.host": "smtp.example.com",
    "email.port": "465",
    "email.user": "me",
    "email.password": SMTP_PASSWORD,
    "email.from": "me@example.com",
    "email.to": "me@example.com, you@example.org",
}


@pytest.fixture
def path(tmp_path):
    return tmp_path / "xdg" / "market-brief" / "config.toml"


@pytest.fixture
def env(tmp_path):
    return {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_the_file_is_under_xdg_config_home(env, path):
    assert config_path(env) == path


@pytest.mark.parametrize("value", [None, "", "relative/folder"])
def test_the_file_is_under_dot_config_otherwise(value, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    env = {} if value is None else {"XDG_CONFIG_HOME": value}
    assert config_path(env) == tmp_path / ".config" / "market-brief" / "config.toml"


def test_defaults_apply_without_a_file(env):
    config = load_config(env)
    assert str(config.db) == "../funding-scanner/funding.db"
    assert config["model"] == "claude-sonnet-5-6"
    assert config.source("model") == "default"
    assert config["anthropic_api_key"] == ""
    assert config.source("anthropic_api_key") is None


def test_the_file_wins_over_defaults(env, path):
    save_file(path, SAVED)
    config = load_config(env)
    assert {key: config[key] for key in SETTINGS} == SAVED
    assert {config.source(key) for key in SETTINGS} == {"config.toml"}


def test_the_environment_wins_over_the_file(env, path):
    save_file(path, SAVED)
    config = load_config({**env, "MARKET_BRIEF_MODEL": " claude-env ", "TELEGRAM_CHAT_ID": "7"})
    assert (config["model"], config.source("model")) == ("claude-env", "environment")
    assert config["telegram.chat_id"] == "7"
    assert config["telegram.bot_token"] == BOT_TOKEN


def test_an_empty_variable_does_not_hide_the_file(env, path):
    save_file(path, SAVED)
    config = load_config({**env, "ANTHROPIC_API_KEY": "  "})
    assert (config["anthropic_api_key"], config.source("anthropic_api_key")) == (
        API_KEY,
        "config.toml",
    )


def test_the_home_folder_is_expanded_in_the_database_path(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert load_config({"MARKET_BRIEF_DB": "~/funding.db"}).db == tmp_path / "funding.db"


def test_an_unknown_key_is_a_programming_error(env):
    with pytest.raises(KeyError):
        load_config(env)["telegram.token"]


def test_the_file_and_its_folder_are_private(path):
    save_file(path, SAVED)
    assert (mode(path), mode(path.parent)) == (0o600, 0o700)
    assert [item.name for item in path.parent.iterdir()] == ["config.toml"]


def test_saving_again_repairs_open_permissions(path):
    write(path, "")
    path.chmod(0o644)
    path.parent.chmod(0o755)
    save_file(path, SAVED)
    assert (mode(path), mode(path.parent)) == (0o600, 0o700)


def test_a_failed_save_keeps_the_old_file(path, monkeypatch):
    save_file(path, SAVED)

    def full_disk(*args):
        raise OSError("no space left on device")

    monkeypatch.setattr(config_module.os, "replace", full_disk)
    with pytest.raises(OSError, match="no space"):
        save_file(path, {"model": "claude-new"})
    assert read_file(path) == SAVED
    assert [item.name for item in path.parent.iterdir()] == ["config.toml"]


def test_the_file_is_plain_toml_without_empty_values(path):
    save_file(path, {key: "" if "." in key else value for key, value in SAVED.items()})
    assert tomllib.loads(path.read_text(encoding="utf-8")) == {
        "db": "/data/funding.db",
        "anthropic_api_key": API_KEY,
        "model": "claude-saved",
    }


def test_special_characters_survive(path):
    odd = {"db": '/data/"quoted" \\ ñ # x.db'}
    save_file(path, odd)
    assert read_file(path) == odd


def test_a_chat_id_can_be_written_as_a_number(path):
    write(path, "[telegram]\nchat_id = -100123\n")
    assert read_file(path) == {"telegram.chat_id": "-100123"}


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (f'model = "x"\nanthropic_api_key = "{API_KEY}\n', r"not valid TOML \(line 2\)"),
        (f"anthropic_api_key = {API_KEY}\n", r"not valid TOML \(line 1\)"),
        (f'api_key = "{API_KEY}"\n', "unknown setting, api_key"),
        (f'[telegram]\ntoken = "{BOT_TOKEN}"\n', "unknown setting, telegram.token"),
        (f'anthropic_api_key = ["{API_KEY}"]\n', "anthropic_api_key in .* must be text"),
        ("model = true\n", "model in .* must be text"),
    ],
)
def test_a_wrong_file_is_explained_without_quoting_it(path, content, message):
    write(path, content)
    with pytest.raises(ConfigError, match=message) as error:
        read_file(path)
    assert "market-brief setup" in str(error.value)
    # A traceback must not show the parser's own error either: it can quote the file.
    assert error.value.__context__ is None or error.value.__suppress_context__
    assert_no_secrets(str(error.value))


def test_a_file_that_is_not_text_is_explained(path):
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ConfigError, match="not valid TOML"):
        read_file(path)


def test_an_unreadable_file_is_explained(path):
    path.mkdir(parents=True)
    with pytest.raises(ConfigError, match="cannot read"):
        read_file(path)


def test_a_config_never_prints_its_values(env, path):
    save_file(path, SAVED)
    config = load_config(env)
    assert_no_secrets(repr(config), str(config), f"{config}")


@pytest.mark.parametrize(
    ("secret", "masked"),
    [
        (API_KEY, "sk-...WXYZ"),
        (BOT_TOKEN, "...QRST"),
        (WEBHOOK, "...KLMN"),
        ("x" * 19, "********"),
        (SMTP_PASSWORD, "********"),
    ],
)
def test_secrets_are_masked(secret, masked):
    assert mask(secret) == masked


def test_only_secrets_are_masked():
    assert {key: shown(key, value) for key, value in SAVED.items()} == {
        **SAVED,
        "anthropic_api_key": "sk-...WXYZ",
        "telegram.bot_token": "...QRST",
        "slack.webhook_url": "...KLMN",
        "email.password": "********",
    }
    assert shown("anthropic_api_key", "") == "not set"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("anthropic_api_key", "my-key"),
        ("anthropic_api_key", "sk-with space"),
        ("anthropic_api_key", "sk-ñandú"),
        ("model", "claude sonnet"),
        ("telegram.bot_token", "test-not-a-real-token"),
        ("telegram.bot_token", "123:abc/../x"),
        ("telegram.chat_id", "my chat"),
        ("telegram.chat_id", "42\n"),
        ("slack.webhook_url", "http://hooks.slack.com/services/T/B/x"),
        ("slack.webhook_url", "https://hooks.slack.comx/services/T/B/x"),
        ("slack.webhook_url", "https://hooks.slack.com.example.com/services/T/B/x"),
        ("slack.webhook_url", "https://hooks.slack.com@example.com/services/T/B/x"),
        ("slack.webhook_url", "https://example.com/https://hooks.slack.com/services/T/B/x"),
        ("slack.webhook_url", "https://example.com/services/T/B/x"),
        ("slack.webhook_url", "https://slack.com/services/T/B/x"),
        ("slack.webhook_url", "https://hooks.slack.com/services/T/B/x y"),
        ("email.host", "smtp example"),
        ("email.host", "smtp://example.com"),
        ("email.host", "example.com:25"),
        ("email.port", "0"),
        ("email.port", "99999"),
        ("email.port", "smtp"),
        ("email.user", "two words"),
        ("email.password", "contraseña"),
        ("email.from", "Me <me@example.org>"),
        ("email.from", "me@example.org\nBcc: you@example.org"),
        ("email.from", "me@localhost"),
        ("email.to", "me@example.org; you@example.org"),
        ("email.to", "me@example.org,"),
        ("slack.webhook_url", " https://hooks.slack.com/services/T/B/x"),
    ],
)
def test_wrong_values_are_described_but_not_repeated(key, value):
    message = problem(key, value)
    assert message.startswith("expected ")
    assert value not in message


@pytest.mark.parametrize("key", SETTINGS)
def test_good_values_have_no_problem(key):
    assert problem(key, SAVED[key]) is None


def test_a_prefix_alone_is_not_a_key():
    assert problem("anthropic_api_key", "sk-") is not None


def test_a_public_channel_is_a_valid_chat_id():
    assert problem("telegram.chat_id", "@my_channel") is None
