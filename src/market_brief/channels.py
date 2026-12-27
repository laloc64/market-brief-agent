"""Where reports are delivered. Every channel hides its credentials and explains its failures."""

from __future__ import annotations

import json
import logging
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any, ClassVar

from funding_scanner.alerts import TELEGRAM_URL, send_telegram

from .config import Config, problem, section_keys
from .report import split_message, title
from .telegram import Html, to_html

logger = logging.getLogger(__name__)

# Says if a converted report still has the same figures, all of them verified.
FigureCheck = Callable[[str], bool]


class ChannelError(Exception):
    """A message was not delivered. The text is short, has no secrets and is safe to print."""


class Channel(ABC):
    name: ClassVar[str]
    section: ClassVar[str]  # its settings are the ones that start with "section."
    limit: ClassVar[int]  # characters per message
    pause: ClassVar[float] = 0  # seconds between the messages of a long text

    def __init__(self, config: Config) -> None:
        self._config = config

    @property
    def keys(self) -> list[str]:
        return section_keys(self.section)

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

    def send(self, text: str, same_figures: FigureCheck | None = None) -> None:
        """Deliver the text, in several messages if it is long, or raise ``ChannelError``.

        ``same_figures`` is given only for reports, and lets the channel change their format.
        """
        if self.problems:
            raise ChannelError("; ".join(self.problems))
        messages = self._messages(text, same_figures)
        for number, message in enumerate(messages, start=1):
            if number > 1:
                time.sleep(self.pause)
            try:
                self._send_message(message)
            except Exception as exc:
                # The original error can include credentials, such as a URL with a token.
                part = f"message {number} of {len(messages)} failed: " if len(messages) > 1 else ""
                raise ChannelError(part + self._reason(exc)) from None

    def _messages(self, text: str, same_figures: FigureCheck | None) -> Sequence[str]:
        return split_message(text, self.limit)

    @abstractmethod
    def _send_message(self, message: str) -> None:
        """Send one message. Any exception means that it was not delivered."""

    @abstractmethod
    def _reason(self, exc: Exception) -> str:
        """Explain a failure in our own words, without quoting the original error."""


class Telegram(Channel):
    name = "Telegram"
    section = "telegram"
    limit = 4000  # Telegram accepts 4096, counting some emoji as two

    def _messages(self, text: str, same_figures: FigureCheck | None) -> Sequence[str]:
        """Reports are sent as HTML, or as they are if that could change a figure."""
        if same_figures:
            try:
                messages = to_html(text, self.limit)
                if same_figures("\n".join(messages)):
                    return messages
            except Exception:
                # A problem with the format must never stop a report.
                logger.debug("the report could not be converted for Telegram", exc_info=True)
            print("note: Telegram gets the report as plain Markdown", file=sys.stderr)
        return super()._messages(text, same_figures)

    def _send_message(self, message: str) -> None:
        send = send_telegram_html if isinstance(message, Html) else send_telegram
        send(self._config["telegram.bot_token"], self._config["telegram.chat_id"], message)

    def _reason(self, exc: Exception) -> str:
        token = "the bot token was refused: copy it again from @BotFather"
        reasons = {
            400: "the message was refused: check the chat id",
            401: token,
            403: "the bot cannot write to this chat: send it a message first, or add it to the "
            "group",
            404: token,
        }
        return _http_reason(exc, "api.telegram.org", reasons)


class Slack(Channel):
    name = "Slack"
    section = "slack"
    limit = 12_000  # of the "markdown" blocks of one message
    pause = 1  # a webhook accepts one message per second

    def _send_message(self, message: str) -> None:
        # The block shows headings and tables. "text" is only for notifications.
        summary = title(message).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        payload = {"text": summary, "blocks": [{"type": "markdown", "text": message}]}
        post_json(self._config["slack.webhook_url"], payload)

    def _reason(self, exc: Exception) -> str:
        reasons = {
            302: "there is no such webhook: check that the URL is complete",
            400: "the message was refused",
            403: "the webhook was refused: check it, or ask an admin of the workspace",
            404: "the webhook does not work any more: create another one in Slack",
            410: "the channel is archived: create a webhook for another one",
        }
        return _http_reason(exc, "hooks.slack.com", reasons)


class Email(Channel):
    name = "Email"
    section = "email"
    limit = sys.maxsize  # one message, however long

    def _send_message(self, message: str) -> None:
        config = self._config
        mail = EmailMessage()
        mail["Subject"] = title(message)
        mail["From"] = config["email.from"]
        mail["To"] = config["email.to"]
        mail["Date"] = formatdate()
        # Both the message id and the greeting would include the name of this computer.
        mail["Message-ID"] = make_msgid(domain=config["email.from"].rpartition("@")[2])
        mail.set_content(message)
        options: dict[str, Any] = {"local_hostname": "localhost", "timeout": 20}

        host, port = config["email.host"], int(config["email.port"])
        context = ssl.create_default_context()  # checks the certificate and the host name
        if port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, context=context, **options)
        else:
            server = smtplib.SMTP(host, port, **options)
        with server:
            if port != 465:
                # It raises an error if the server has no TLS, so nothing is sent unencrypted.
                server.starttls(context=context)
            server.login(config["email.user"], config["email.password"])
            refused = server.send_message(mail)
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)

    def _reason(self, exc: Exception) -> str:
        host = self._config["email.host"]
        # From specific to general: SMTP and TLS errors are also OSError.
        reasons: list[tuple[type[Exception], str]] = [
            (
                smtplib.SMTPAuthenticationError,
                "the server refused the user or the password: many services, such as Gmail, need "
                "an app password",
            ),
            (smtplib.SMTPSenderRefused, "the server refused the sender: check email.from"),
            (
                smtplib.SMTPRecipientsRefused,
                "the server refused one or more recipients: check email.to",
            ),
            (
                smtplib.SMTPNotSupportedError,
                "the server has no encryption or sign-in on this port: check email.port",
            ),
            (smtplib.SMTPServerDisconnected, "the server closed the connection: try again later"),
            (smtplib.SMTPException, "the server refused the message"),
            (ssl.SSLCertVerificationError, f"the certificate of {host} is not valid"),
            (ssl.SSLError, "the connection could not be encrypted: check email.port"),
            (OSError, f"could not connect to {host}: check email.host and email.port"),
        ]
        for kind, reason in reasons:
            if isinstance(exc, kind):
                return reason
        return "the message was not accepted"


CHANNELS: tuple[type[Channel], ...] = (Telegram, Slack, Email)


def configured_channels(config: Config) -> list[Channel]:
    return [channel for kind in CHANNELS if (channel := kind(config)).is_configured]


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirection could send the report to a host that is not allowed."""

    def redirect_request(self, *args: Any) -> None:
        return None


def send_telegram_html(token: str, chat_id: str, message: str) -> None:
    """Like funding-scanner's ``send_telegram``, which only sends plain text."""
    payload = {"chat_id": chat_id, "text": message, "parse_mode": "HTML"}
    if not json.loads(post_json(TELEGRAM_URL.format(token=token), payload)).get("ok"):
        raise RuntimeError("Telegram did not accept the message")


def post_json(url: str, payload: dict[str, Any], timeout: float = 10.0) -> bytes:
    """Return the answer. Any answer that is not a success raises an error."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.build_opener(_NoRedirects).open(request, timeout=timeout) as response:
        return response.read()


def _http_reason(exc: Exception, host: str, reasons: dict[int, str]) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 429:
            return "too many messages: try again in a few minutes"
        return reasons.get(exc.code, f"{host} answered HTTP {exc.code}")
    if isinstance(exc, OSError):
        return f"could not connect to {host}"
    return "the message was not accepted"
