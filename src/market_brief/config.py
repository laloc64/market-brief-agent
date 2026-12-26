"""Settings: environment variables first, then ``config.toml``, then defaults.

The file holds secrets in plain text, so it is written with mode 600 in a folder with mode 700.
No message of this module includes a value read from the file or the environment.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomli_w

from .agent import DEFAULT_MODEL

DEFAULT_DB = "../funding-scanner/funding.db"
START_OVER = "fix it, or delete it and run `market-brief setup`"
HEADER = "# Written by `market-brief setup`. It holds secrets: do not share or commit it.\n\n"


# Plain addresses, without a name: "me@example.com".
_ADDRESS = r"[A-Za-z0-9.!#$%&'*+/=?^_{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"


class ConfigError(Exception):
    """The configuration file cannot be used."""


@dataclass(frozen=True)
class Setting:
    key: str  # "section.name" in the file, or just "name" at the top level
    env: str
    pattern: str  # the whole value must match
    expected: str  # what the pattern means, for error messages
    default: str = ""
    secret: bool = False


SETTINGS = {
    setting.key: setting
    for setting in (
        Setting("db", "MARKET_BRIEF_DB", r".+", "a file path", default=DEFAULT_DB),
        Setting(
            "anthropic_api_key",
            "ANTHROPIC_API_KEY",
            r"sk-[!-~]+",
            'a Claude API key, which starts with "sk-" and has no spaces',
            secret=True,
        ),
        Setting(
            "model", "MARKET_BRIEF_MODEL", r"[!-~]+", "a model ID without spaces", DEFAULT_MODEL
        ),
        Setting(
            "telegram.bot_token",
            "TELEGRAM_BOT_TOKEN",
            r"[0-9]+:[A-Za-z0-9_-]+",
            "a bot token from @BotFather, such as 123456:ABC...",
            secret=True,
        ),
        Setting(
            "telegram.chat_id",
            "TELEGRAM_CHAT_ID",
            r"-?[0-9]+|@[A-Za-z0-9_]+",
            "a numeric chat id or a public @channel name",
        ),
        Setting(
            "slack.webhook_url",
            "SLACK_WEBHOOK_URL",
            r"https://hooks\.slack\.com/[A-Za-z0-9/_-]+",
            'an incoming webhook URL, which starts with "https://hooks.slack.com/"',
            secret=True,
        ),
        Setting(
            "email.host",
            "MARKET_BRIEF_SMTP_HOST",
            r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*",
            "the name of an SMTP server, such as smtp.example.com",
        ),
        Setting(
            "email.port",
            "MARKET_BRIEF_SMTP_PORT",
            r"[1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}",
            "a port number, usually 587 or 465",
            default="587",
        ),
        Setting("email.user", "MARKET_BRIEF_SMTP_USER", r"[!-~]+", "a user name without spaces"),
        Setting(
            "email.password",
            "MARKET_BRIEF_SMTP_PASSWORD",
            r"[ -~]+",
            "a password without accents or other special letters",
            secret=True,
        ),
        Setting(
            "email.from", "MARKET_BRIEF_EMAIL_FROM", _ADDRESS, "an address like me@example.com"
        ),
        Setting(
            "email.to",
            "MARKET_BRIEF_EMAIL_TO",
            rf"{_ADDRESS}(?:, *{_ADDRESS})*",
            "one or more addresses separated by commas",
        ),
    )
}


class Config:
    """The value of every setting and where it came from."""

    def __init__(self, path: Path, saved: Mapping[str, str], env: Mapping[str, str]) -> None:
        self.path = path
        self._values: dict[str, str] = {}
        self._sources: dict[str, str] = {}
        for key, setting in SETTINGS.items():
            # An empty variable counts as not set, as in a .env file with blanks to fill in.
            for value, source in (
                (env.get(setting.env, "").strip(), "environment"),
                (saved.get(key, ""), "config.toml"),
                (setting.default, "default"),
            ):
                if value:
                    self._values[key], self._sources[key] = value, source
                    break

    def __getitem__(self, key: str) -> str:
        """The value, or an empty string if the setting has none."""
        return self._values.get(SETTINGS[key].key, "")

    def __repr__(self) -> str:
        return f"Config({str(self.path)!r})"  # never the values: some are secrets

    def source(self, key: str) -> str | None:
        """``environment``, ``config.toml`` or ``default``; None if the setting has no value."""
        return self._sources.get(SETTINGS[key].key)

    @property
    def db(self) -> Path:
        return Path(self["db"]).expanduser()


def config_home(env: Mapping[str, str]) -> Path:
    """``XDG_CONFIG_HOME``, or ``~/.config``. The XDG specification ignores relative paths."""
    folder = Path(env.get("XDG_CONFIG_HOME", ""))
    return folder if folder.is_absolute() else Path.home() / ".config"


def config_path(env: Mapping[str, str]) -> Path:
    return config_home(env) / "market-brief" / "config.toml"


def load_config(env: Mapping[str, str]) -> Config:
    path = config_path(env)
    return Config(path, read_file(path), env)


def read_file(path: Path) -> dict[str, str]:
    """The settings saved in the file, by key. Empty if there is no file."""
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror}") from None
    except ValueError as exc:
        # The parser's message can quote the file, so only the line number is kept.
        line = re.search(r"at line (\d+)", str(exc))
        where = f" (line {line[1]})" if line else ""
        raise ConfigError(f"{path} is not valid TOML{where}: {START_OVER}") from None

    values = {}
    for key, value in _flatten(document).items():
        if key not in SETTINGS:
            raise ConfigError(f"{path} has an unknown setting, {key}: {START_OVER}")
        # Numbers are accepted because a chat id looks like one. bool is an int in Python.
        if not isinstance(value, str | int) or isinstance(value, bool):
            raise ConfigError(f"{key} in {path} must be text in quotes: {START_OVER}")
        values[key] = str(value).strip()
    return values


def save_file(path: Path, values: Mapping[str, str]) -> None:
    """Replace the file with these settings, readable only by its owner."""
    document: dict[str, Any] = {}
    for key, value in values.items():
        if value:
            section, _, name = SETTINGS[key].key.rpartition(".")
            (document.setdefault(section, {}) if section else document)[name] = value

    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    # mkstemp creates the file with mode 600, so the secrets are never readable by others, and
    # replacing the old file in one step never leaves half a configuration.
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".config-")
    try:
        with open(handle, "w", encoding="utf-8") as file:
            file.write(HEADER + tomli_w.dumps(document))
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def section_keys(section: str) -> list[str]:
    return [key for key in SETTINGS if key.startswith(f"{section}.")]


def problem(key: str, value: str) -> str | None:
    """What is wrong with a value, without repeating it, or None if it looks right."""
    setting = SETTINGS[key]
    if re.fullmatch(setting.pattern, value):
        return None
    return f"expected {setting.expected}"


def mask(secret: str) -> str:
    """Enough of a secret to recognize it: ``sk-...abcd``. Short ones are hidden completely."""
    if len(secret) < 20:
        return "********"
    return f"{'sk-' if secret.startswith('sk-') else ''}...{secret[-4:]}"


def shown(key: str, value: str) -> str:
    """A value as it can be printed."""
    if not value:
        return "not set"
    return mask(value) if SETTINGS[key].secret else value


def _flatten(document: Mapping[str, Any]) -> dict[str, Any]:
    flat = {}
    for name, value in document.items():
        if isinstance(value, dict):
            flat.update({f"{name}.{inner}": item for inner, item in value.items()})
        else:
            flat[name] = value
    return flat
