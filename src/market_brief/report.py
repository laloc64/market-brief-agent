"""Finish a report: verification footer, file name and Telegram-sized messages."""

from __future__ import annotations

from pathlib import Path

from .verify import VerificationResult

# Telegram accepts 4096 characters per message, counting some emoji as two.
TELEGRAM_LIMIT = 4000


def add_footer(report: str, result: VerificationResult) -> str:
    """Append the line that says how many figures were traced to a tool."""
    return f"{report.rstrip()}\n\nVerified figures: {result.verified}/{result.total}\n"


def unverified_path(path: Path) -> Path:
    """``reports/2026-12-24.md`` becomes ``reports/2026-12-24.unverified.md``."""
    return path.with_name(f"{path.stem}.unverified{path.suffix}")


def save_report(report: str, path: Path, result: VerificationResult) -> Path:
    """Write the report and return its path, which is marked if any figure is unverified."""
    target = unverified_path(path) if result.unverified else path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report, encoding="utf-8")
    return target


def split_message(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    """Split text into messages of at most ``limit`` characters, between lines when possible."""
    messages = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > limit:
            messages.append(current)
            current = ""
        while len(line) > limit:
            messages.append(line[:limit])
            line = line[limit:]
        current += line
    messages.append(current)
    return [message.strip("\n") for message in messages if message.strip()]
