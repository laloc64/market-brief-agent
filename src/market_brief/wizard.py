"""``market-brief setup``: ask for every setting and save the configuration file."""

from __future__ import annotations

import getpass
import sys
import warnings
from collections.abc import Callable, Mapping
from pathlib import Path

from .channels import CHANNELS, configured_channels
from .config import (
    SETTINGS,
    ConfigError,
    config_path,
    load_config,
    problem,
    read_file,
    save_file,
    section_keys,
    shown,
)
from .db import ReadOnlyStore, StoreError

Ask = Callable[[str], str]

REMOVE = "-"

LABELS = {
    "telegram.bot_token": "Bot token",
    "telegram.chat_id": "Chat id",
    "slack.webhook_url": "Incoming webhook URL",
    "email.host": "SMTP server",
    "email.port": "Port",
    "email.user": "User",
    "email.password": "App password",
    "email.from": "Sender address",
    "email.to": "Recipients, separated by commas",
}


def ask_hidden(prompt: str) -> str:
    """``getpass``, but failing instead of showing what is typed when it cannot hide it."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise ConfigError("this terminal cannot hide what you type") from None


def run_setup(env: Mapping[str, str], ask: Ask = input, ask_secret: Ask = ask_hidden) -> int:
    """Returns 0 if the configuration was saved and 1 if it was not."""
    path = config_path(env)
    try:
        values = _ask_everything(read_file(path), ask, ask_secret)
        _print_summary(values, env)
        save = _yes_or_no(f"Save to {path}?", True, ask)
    except (KeyboardInterrupt, EOFError):
        print()
        save = False
    if not save:
        print("Nothing was saved.")
        return 1
    save_file(path, values)
    print(f"Saved to {path}, readable only by you.")
    if configured_channels(load_config(env)):
        print("Next: market-brief test, to check that your channels work")
    else:
        print("Next: market-brief run")
    return 0


def is_interactive() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


def _ask_everything(saved: Mapping[str, str], ask: Ask, ask_secret: Ask) -> dict[str, str]:
    print("Press Enter to accept the value in brackets. Ctrl+C leaves without saving.\n")
    values = {
        "db": _ask_database(saved.get("db", ""), ask),
        "anthropic_api_key": _ask_value(
            "anthropic_api_key", "Claude API key", saved, ask_secret, optional=True
        ),
        "model": _ask_value("model", "Claude model", saved, ask),
    }
    for channel in CHANNELS:
        keys = section_keys(channel.section)
        # Answering no removes the saved settings of the channel.
        if _yes_or_no(f"Send reports by {channel.name}?", any(map(saved.get, keys)), ask):
            for key in keys:
                asker = ask_secret if SETTINGS[key].secret else ask
                if key == "email.from" and problem(key, values["email.user"]) is None:
                    # The user is often the address of the sender, so suggest it.
                    saved = {key: values["email.user"], **saved}
                values[key] = _ask_value(key, f"  {LABELS[key]}", saved, asker)
    return values


def _ask_database(saved: str, ask: Ask) -> str:
    """Ask until the answer is a database that funding-scanner wrote. Returns its full path."""
    current = saved or SETTINGS["db"].default
    while True:
        answer = ask(f"funding-scanner database [{current}]: ").strip() or current
        path = Path(answer).expanduser()
        try:
            ReadOnlyStore(path).close()
        except StoreError as exc:
            print(f"  {exc}")
        else:
            # The full path, because the command can run later from another folder.
            return str(path.resolve())


def _ask_value(
    key: str, label: str, saved: Mapping[str, str], ask: Ask, optional: bool = False
) -> str:
    """Ask until the answer looks right. An optional value can be left empty or removed."""
    setting = SETTINGS[key]
    current = saved.get(key, "") or setting.default
    hints = ["hidden"] if setting.secret else []
    if optional:
        hints.append(f"{REMOVE} to remove it" if current else "Enter to skip")
    hint = f" ({', '.join(hints)})" if hints else ""
    default = f" [{shown(key, current)}]" if current else ""
    while True:
        answer = ask(f"{label}{hint}{default}: ").strip()
        if optional and (answer == REMOVE or not (answer or current)):
            return ""
        answer = answer or current
        wrong = problem(key, answer)
        if wrong is None:
            return answer
        print(f"  Not valid: {wrong}.")


def _yes_or_no(question: str, default: bool, ask: Ask) -> bool:
    while True:
        answer = ask(f"{question} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes", "n", "no"):
            return answer[0] == "y"
        print("  Answer y or n.")


def _print_summary(values: Mapping[str, str], env: Mapping[str, str]) -> None:
    print("\nSummary")
    for key, setting in SETTINGS.items():
        print(f"  {key:<20} {shown(key, values.get(key, ''))}")
        if env.get(setting.env, "").strip():
            print(f"  {'':<20} {setting.env} is set in this terminal and is used instead")
    print()
