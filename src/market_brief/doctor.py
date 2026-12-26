"""``market-brief doctor``: check the whole setup without using the network or writing anything."""

from __future__ import annotations

import json
import os
import shlex
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from .channels import Channel, configured_channels
from .config import SETTINGS, Config, ConfigError, config_path, load_config, problem, shown
from .db import ReadOnlyStore, StoreError
from .tools import Toolbox

# The default window of a report. With older data, a report has no funding history.
MAX_AGE_HOURS = 24

SETUP = "run `market-brief setup`"


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""


def run_doctor(env: Mapping[str, str], now: datetime) -> int:
    """Print every check. Returns 0 if all pass and 1 if any fails."""
    checks = run_checks(env, now)
    for check in checks:
        print(f"{'✓' if check.ok else '✗'} {check.name}: {check.detail}")
        if check.fix:
            print(f"    To fix it: {check.fix}")
    failed = sum(not check.ok for check in checks)
    print()
    if failed:
        print(f"{failed} problem{'s' if failed > 1 else ''} found.")
    else:
        print("Everything looks good.")
    return 1 if failed else 0


def run_checks(env: Mapping[str, str], now: datetime) -> list[Check]:
    path = config_path(env)
    try:
        config = load_config(env)
    except ConfigError as exc:
        # The other checks need the settings, so they would only add misleading problems.
        fix = "correct the file and run doctor again, because the other checks need it"
        return [Check("Configuration", False, str(exc), fix), *_permissions(path)]
    return [
        _file(path),
        *_permissions(path),
        *_database(config, now),
        _api_key(config),
        _model(config),
        *_channels(config),
    ]


def _file(path: Path) -> Check:
    if path.exists():
        return Check("Configuration", True, str(path))
    detail = "no file, using environment variables and defaults"
    return Check("Configuration", True, detail)


def _permissions(path: Path) -> list[Check]:
    # Windows does not have these permissions.
    if os.name != "posix" or not path.exists():
        return []
    fixes = []
    for target, wanted in ((path.parent, "700"), (path, "600")):
        if stat.S_IMODE(target.stat().st_mode) & 0o077:
            fixes.append(f"chmod {wanted} {shlex.quote(str(target))}")
    if fixes:
        detail = "other users of this computer could read your secrets"
        return [Check("Permissions", False, detail, " && ".join(fixes))]
    return [Check("Permissions", True, "only you can read the file")]


def _database(config: Config, now: datetime) -> list[Check]:
    try:
        with ReadOnlyStore(config.db) as store:
            result = Toolbox(store, now).run("get_data_health", {})
    except StoreError as exc:
        return [Check("Database", False, str(exc), _fix(config, "db"))]
    if result.is_error:
        fix = "try again in a minute; if it still fails, the file is damaged: restore a copy"
        return [Check("Database", False, f"{config.db} could not be read", fix)]

    health = json.loads(result.content)
    age = health["hours_since_last_reading"]
    if age is None:
        fix = "collect readings with `funding-scanner scan`"
        return [Check("Database", False, f"{config.db} has no readings", fix)]
    detail = f"{config.db}, {health['total_rows']} readings, the last one {age} hours ago"
    if Decimal(age) > MAX_AGE_HOURS:
        fix = "check that funding-scanner is still running on a schedule"
        database = Check("Database", False, detail, fix)
    else:
        database = Check("Database", True, detail)

    if health["hash_chain_intact"]:
        return [database, Check("Hash chain", True, "intact")]
    detail = f"broken at row {health['first_broken_row']}: stored data was changed or damaged"
    fix = "do not trust reports made from this file; restore a copy or start a new database"
    return [database, Check("Hash chain", False, detail, fix)]


def _api_key(config: Config) -> Check:
    key = "anthropic_api_key"
    value = config[key]
    if not value:
        fix = f"{SETUP} or set {SETTINGS[key].env}; `run --offline` works without it"
        return Check("Claude API key", False, "not set", fix)
    if wrong := problem(key, value):
        return Check("Claude API key", False, f"not valid: {wrong}", _fix(config, key))
    detail = f"{shown(key, value)}, {_source(config, [key])} (not tried: that would use the API)"
    return Check("Claude API key", True, detail)


def _model(config: Config) -> Check:
    if wrong := problem("model", config["model"]):
        return Check("Model", False, f"not valid: {wrong}", _fix(config, "model"))
    return Check("Model", True, f"{config['model']}, {_source(config, ['model'])}")


def _channels(config: Config) -> list[Check]:
    channels = configured_channels(config)
    if not channels:
        return [Check("Channels", True, "none configured, so reports are only saved as files")]
    return [_channel(config, channel) for channel in channels]


def _channel(config: Config, channel: Channel) -> Check:
    if channel.problems:
        return Check(channel.name, False, "; ".join(channel.problems), _fix(config, *channel.keys))
    detail = f"settings complete, {_source(config, channel.keys)}"
    return Check(channel.name, True, f"{detail} (`market-brief test` sends a message)")


def _fix(config: Config, *keys: str) -> str:
    """Setup cannot correct a value that comes from a variable, because the variable wins."""
    variables = [SETTINGS[key].env for key in keys if config.source(key) == "environment"]
    if variables:
        return f"check {' and '.join(variables)} (the environment wins over the file), or {SETUP}"
    return SETUP


def _source(config: Config, keys: Sequence[str]) -> str:
    """Where the values come from, setting by setting if they are mixed."""
    names = {"environment": "from the environment", "default": "the default"}
    sources = {key: config.source(key) or "" for key in keys}
    texts = {key: names.get(source, f"from {source}") for key, source in sources.items()}
    if len(set(texts.values())) == 1:
        return next(iter(texts.values()))
    return ", ".join(f"{key} {text}" for key, text in texts.items())
