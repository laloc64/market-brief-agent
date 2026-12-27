"""Shared fixtures. Nothing here touches the network."""

from __future__ import annotations

import copy
import json
import smtplib
import socket
import ssl
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest
from anthropic.types import Message
from funding_scanner.exchanges import perp_symbol, snapshot_from_ccxt
from funding_scanner.models import FundingSnapshot
from funding_scanner.storage import SnapshotStore

from market_brief import channels
from market_brief.config import SETTINGS

# Copy of funding-scanner's sample data. Hyperliquid has no open interest in it.
SAMPLE = Path(__file__).parent / "fixtures" / "ccxt_responses.json"
EXCHANGES = ("binanceusdm", "bybit", "okx", "hyperliquid")
BASES = ("BTC", "ETH", "SOL")
NOW = datetime(2026, 12, 10, 21, 0, tzinfo=UTC)
SCAN_TIMES = (NOW - timedelta(hours=30), NOW - timedelta(hours=2), NOW)

# Made-up secrets, long enough to be masked instead of hidden. No output may contain them.
API_KEY = "sk-test-not-a-real-key-WXYZ"
BOT_TOKEN = "123456789:test-not-a-real-token-QRST"
WEBHOOK = "https://hooks.slack.com/services/test/not-a-real-webhook-KLMN"
SMTP_PASSWORD = "app not-a-real GHIJ"
SECRETS = (API_KEY, BOT_TOKEN, WEBHOOK, SMTP_PASSWORD)

SnapshotFactory = Callable[[datetime], list[FundingSnapshot]]


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Block connections and other programs, and hide the real settings from the tests."""

    def refuse(*args: object) -> None:
        raise AssertionError("tests must not use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)

    def refuse_program(*args: object, **kwargs: object) -> None:
        raise AssertionError("tests must not run other programs, such as systemctl")

    monkeypatch.setattr(subprocess, "run", refuse_program)
    monkeypatch.setattr(channels.time, "sleep", lambda seconds: None)
    for name in ("XDG_CONFIG_HOME", *(setting.env for setting in SETTINGS.values())):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


def assert_no_secrets(*outputs: str) -> None:
    for output in outputs:
        assert "not-a-real" not in output  # the middle of every made-up secret
        for secret in SECRETS:
            # The masked form shows the last 4 characters, so look for anything longer.
            assert secret[4:-4] not in output
            assert secret[-5:] not in output


class FakeClient:
    """Stands in for ``anthropic.Anthropic``: plays back replies and records the requests."""

    def __init__(self, *replies: Message | Exception) -> None:
        self.messages = self
        self.requests: list[dict[str, Any]] = []
        self._replies = list(replies)

    def create(self, **request: Any) -> Message:
        self.requests.append(copy.deepcopy(request))
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def reply(stop_reason: str, *content: dict[str, Any], **usage: int) -> Message:
    """A response of the Claude API, built with the SDK's own types."""
    return Message.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-test",
            "content": list(content),
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 10, **usage},
        }
    )


def text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value}


def tool_use(name: str, tool_input: dict[str, Any], call_id: str = "toolu_1") -> dict[str, Any]:
    return {"type": "tool_use", "id": call_id, "name": name, "input": tool_input}


@pytest.fixture
def telegram(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    """Replace both Telegram senders with a list of (token, chat id, text or ``Html``)."""
    sent: list[tuple[str, str, str]] = []
    for sender in ("send_telegram", "send_telegram_html"):
        monkeypatch.setattr(channels, sender, lambda *message: sent.append(message))
    return sent


@pytest.fixture
def slack(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """Replace the Slack request with a list of (URL, payload)."""
    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(channels, "post_json", lambda *request: sent.append(request))
    return sent


class FakeSMTP:
    """Stands in for ``smtplib.SMTP`` and records what the program does with the server."""

    def __init__(self) -> None:
        self.steps: list[Any] = []
        self.mails: list[EmailMessage] = []
        self.fails: dict[str, Exception] = {}  # by step
        self.refused: dict[str, Any] = {}

    def connect(self, kind: str) -> Callable[..., FakeSMTP]:
        def factory(host: str, port: int, **options: Any) -> FakeSMTP:
            self._step("connect", kind, host, port)
            self.options = options
            return self

        return factory

    def _step(self, name: str, *details: Any) -> None:
        self.steps.append((name, *details))
        if name in self.fails:
            raise self.fails[name]

    def starttls(self, context: ssl.SSLContext) -> None:
        self.options["context"] = context
        self._step("starttls")

    def login(self, user: str, password: str) -> None:
        self._step("login", user, password)

    def send_message(self, mail: EmailMessage) -> dict[str, Any]:
        self._step("send")
        self.mails.append(mail)
        return self.refused

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.steps.append(("quit",))


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> FakeSMTP:
    fake = FakeSMTP()
    monkeypatch.setattr(smtplib, "SMTP", fake.connect("plain"))
    monkeypatch.setattr(smtplib, "SMTP_SSL", fake.connect("tls"))
    return fake


@pytest.fixture(scope="session")
def sample_scan() -> SnapshotFactory:
    """Build the 12 sample snapshots of one scan, taken at the given time."""
    responses = json.loads(SAMPLE.read_text(encoding="utf-8"))

    def scan(fetched_at: datetime) -> list[FundingSnapshot]:
        snapshots = []
        for exchange in EXCHANGES:
            data = responses[exchange]
            for base in BASES:
                symbol = perp_symbol(exchange, base)
                open_interest = data["open_interest"].get(symbol)
                snapshots.append(
                    snapshot_from_ccxt(
                        exchange, base, symbol, data["funding"][symbol], open_interest, fetched_at
                    )
                )
        return snapshots

    return scan


@pytest.fixture
def db_path(tmp_path: Path, sample_scan: SnapshotFactory) -> Path:
    """Database with the sample scan stored 30 hours ago, 2 hours ago and now."""
    path = tmp_path / "funding.db"
    with SnapshotStore(path) as store:
        for moment in SCAN_TIMES:
            store.append(sample_scan(moment))
    return path
