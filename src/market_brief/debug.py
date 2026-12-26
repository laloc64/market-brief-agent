"""``--debug``: full tracebacks, only in a terminal and with the secrets hidden.

Modules log the errors they handle with ``logger.debug(..., exc_info=True)``. Nobody sees those
records unless this module shows them, so they can never reach a notice, a channel or a log file.
"""

from __future__ import annotations

import logging
import sys
import traceback
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from urllib.parse import quote, urlsplit

from .config import SETTINGS, ConfigError, config_path, read_file

logger = logging.getLogger("market_brief")


@contextmanager
def show_tracebacks(env: Mapping[str, str]) -> Iterator[None]:
    """Print the traceback of every handled error to stderr, if it is a terminal."""
    if not sys.stderr.isatty():
        # With a timer or a redirection the output is stored somewhere.
        print("note: --debug shows tracebacks only in a terminal", file=sys.stderr)
        yield
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_TracebackFormatter(_secrets(env)))
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)


class _TracebackFormatter(logging.Formatter):
    def __init__(self, secrets: Sequence[str]) -> None:
        super().__init__()
        self._secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        text = f"debug: {record.getMessage()}"
        if record.exc_info and record.exc_info[1]:
            text += f"\n{_full_traceback(record.exc_info[1])}"
        for secret in self._secrets:
            text = text.replace(secret, "[secret]")
        return text


def _full_traceback(error: BaseException) -> str:
    """The whole chain, oldest first, with the errors hidden by ``raise ... from None``."""
    parts: list[str] = []
    current: BaseException | None = error
    while current is not None:
        parts.append("".join(traceback.format_exception(current, chain=False)))
        current = current.__cause__ or current.__context__
    return "\nWhile handling that error:\n\n".join(reversed(parts))


def _secrets(env: Mapping[str, str]) -> list[str]:
    """Every secret of the environment and the file, in the forms an error can show it."""
    try:
        saved = read_file(config_path(env))
    except ConfigError:
        saved = {}
    forms = set()
    for key, setting in SETTINGS.items():
        if setting.secret:
            for value in (env.get(setting.env, "").strip(), saved.get(key, "")):
                forms |= {value, quote(value), quote(value, safe=""), repr(value)[1:-1]}
                # Errors about a URL can quote only its path.
                if value.startswith("https://") and len(path := urlsplit(value).path) > 1:
                    forms.add(path)
    # Longest first, so that no part of a secret is left behind.
    return sorted(forms - {""}, key=len, reverse=True)
