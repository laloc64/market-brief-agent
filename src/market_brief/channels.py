"""Where reports are delivered. Every channel sends plain text and hides its credentials."""

from __future__ import annotations

import urllib.error
from abc import ABC, abstractmethod

from funding_scanner.alerts import send_telegram

from .config import SETTINGS, Config, problem
from .report import split_message


class ChannelError(Exception):
    """A message was not delivered. The text is short, has no secrets and is safe to print."""


class Channel(ABC):
    name: str
    section: str  # its settings are the ones that start with "section."

    def __init__(self, config: Config) -> None:
        self._config = config

    @property
    def is_configured(self) -> bool:
        """True if the user gave any of its settings, even if others are missing."""
        return any(self._config.source(key) not in (None, "default") for key in self.keys)

    @property
    def problems(self) -> list[str]:
        """What must be fixed before sending. Checked without using the network."""
        found = []
        for key in self.keys:
            value = self._config[key]
            if not value:
                found.append(f"{key} is not set")
            elif wrong := problem(key, value):
                found.append(f"{key} is not valid: {wrong}")
        return found

    @abstractmethod
    def send(self, text: str) -> None:
        """Deliver the text or raise ``ChannelError``."""

    @property
    def keys(self) -> list[str]:
        return [key for key in SETTINGS if key.startswith(f"{self.section}.")]


class Telegram(Channel):
    name = "Telegram"
    section = "telegram"

    def send(self, text: str) -> None:
        messages = split_message(text)
        for number, message in enumerate(messages, start=1):
            try:
                send_telegram(
                    self._config["telegram.bot_token"], self._config["telegram.chat_id"], message
                )
            except Exception as exc:
                # The original error can include the URL, which has the token: never pass it on.
                part = f"message {number} of {len(messages)} failed: " if len(messages) > 1 else ""
                raise ChannelError(part + _telegram_reason(exc)) from None


_TELEGRAM_REASONS = {
    400: "the message was refused: check the chat id",
    401: "the bot token was refused: copy it again from @BotFather",
    403: "the bot cannot write to this chat: send it a message first, or add it to the group",
    404: "the bot token was refused: copy it again from @BotFather",
    429: "too many messages: try again in a few minutes",
}


def _telegram_reason(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return _TELEGRAM_REASONS.get(exc.code, f"api.telegram.org answered HTTP {exc.code}")
    if isinstance(exc, OSError):
        return "could not connect to api.telegram.org"
    return "the message was not accepted"


CHANNELS: tuple[type[Channel], ...] = (Telegram,)


def configured_channels(config: Config) -> list[Channel]:
    return [channel for kind in CHANNELS if (channel := kind(config)).is_configured]
