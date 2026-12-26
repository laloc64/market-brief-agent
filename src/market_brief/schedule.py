"""``market-brief schedule``: a systemd user timer that runs ``run --send`` once a day.

It only touches ``market-brief.service`` and ``market-brief.timer`` in the user's own folder.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from .channels import configured_channels
from .config import Config, config_home, config_path, read_file
from .db import ReadOnlyStore, StoreError

SERVICE = "market-brief.service"
TIMER = "market-brief.timer"
MARK = "# Written by `market-brief schedule`: run it again to change this file, or with --off.\n"


class ScheduleError(Exception):
    """The timer could not be installed, removed or read."""


def install(time: str, env: Mapping[str, str]) -> int:
    """Install the timer, or replace it, to run every day at ``time`` (HH:MM, local time)."""
    _check_saved_settings(env)
    folder = _unit_folder(env)
    units = {SERVICE: _service(env), TIMER: _timer(time)}
    for name in units:
        _refuse_foreign(folder / name)
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in units.items():
        (folder / name).write_text(content, encoding="utf-8")
    _systemctl("daemon-reload")
    # Forget the previous run. Otherwise systemd could see the new time as missed and run now.
    _systemctl("stop", TIMER)
    _systemctl("clean", "--what=state", TIMER)
    _systemctl("enable", "--now", TIMER)
    print(f"Scheduled: `market-brief run --send` every day at {time}, local time.")
    print(f"Reports are saved in {Path.cwd() / 'reports'}.")
    return status()


def remove(env: Mapping[str, str]) -> int:
    folder = _unit_folder(env)
    units = [folder / name for name in (SERVICE, TIMER) if (folder / name).exists()]
    if not units:
        print("Nothing was scheduled.")
        return 0
    for unit in units:
        _refuse_foreign(unit)
    if folder / TIMER in units:
        _systemctl("disable", "--now", TIMER)
        _systemctl("clean", "--what=state", TIMER)
    for unit in units:
        unit.unlink()
    _systemctl("daemon-reload")
    print("The daily report is no longer scheduled. Your settings and reports were not changed.")
    return 0


def status() -> int:
    """Print the next run. Returns 1 if nothing is scheduled."""
    timer = _properties(TIMER, "ActiveState", "NextElapseUSecRealtime")
    if timer.get("ActiveState") != "active":
        print("Nothing is scheduled: use `market-brief schedule --time HH:MM`.")
        return 1
    print(f"Next run: {timer.get('NextElapseUSecRealtime') or 'now'}")
    # systemd keeps this only until the computer restarts; the journal keeps it for longer.
    service = _properties(SERVICE, "Result", "ExecMainExitTimestamp")
    if finished := service.get("ExecMainExitTimestamp"):
        failed = f"failed, see `journalctl --user -u {SERVICE}`"
        print(f"Last run: {finished} ({'ok' if service.get('Result') == 'success' else failed})")
    if not _runs_without_a_session():
        print(
            "\nThe timer works only while you are logged in. To run it also when you are not, "
            "and after a restart, type this once:\n    loginctl enable-linger"
        )
    return 0


def _check_saved_settings(env: Mapping[str, str]) -> None:
    """A timer does not see the variables of this terminal, so the file must be enough."""
    path = config_path(env)
    config = Config(path, read_file(path), {})
    missing = []
    if not config["anthropic_api_key"]:
        missing.append("the Claude API key is not saved")
    channels = configured_channels(config)
    if all(channel.problems for channel in channels):
        missing.append("no channel is ready")
    try:
        ReadOnlyStore(config.db).close()
    except StoreError as exc:
        missing.append(str(exc))
    if missing:
        raise ScheduleError(
            f"the timer could not work: {'; '.join(missing)}. It does not see the variables of "
            "this terminal, so save the settings with `market-brief setup`"
        )


def _service(env: Mapping[str, str]) -> str:
    lines = [
        "[Unit]",
        "Description=market-brief: write and send the daily report",
        "",
        "[Service]",
        "Type=oneshot",
        f"WorkingDirectory={_escape(str(Path.cwd()))}",
    ]
    home = env.get("XDG_CONFIG_HOME", "")
    if os.path.isabs(home):
        # systemd may not know this variable, and the settings are saved under it.
        lines.append(f'Environment="XDG_CONFIG_HOME={_quoted(home)}"')
    python = _quoted(sys.executable).replace("$", "$$")
    # -P keeps Python from importing modules out of the working directory.
    lines.append(f'ExecStart="{python}" -P -m market_brief run --send')
    lines.append("TimeoutStartSec=30min")
    return MARK + "\n".join(lines) + "\n"


def _timer(time: str) -> str:
    return (
        f"{MARK}[Unit]\n"
        f"Description=market-brief every day at {time}\n\n"
        "[Timer]\n"
        f"OnCalendar=*-*-* {time}:00\n"
        # If the computer was off at that time, run when it is on again.
        "Persistent=true\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def _escape(text: str) -> str:
    return text.replace("%", "%%")


def _quoted(text: str) -> str:
    """Text for the inside of a double-quoted value."""
    return _escape(text.replace("\\", "\\\\").replace('"', '\\"'))


def _refuse_foreign(unit: Path) -> None:
    if unit.exists() and not unit.read_text(encoding="utf-8").startswith(MARK):
        raise ScheduleError(f"{unit} was not written by this program, so it was not changed")


def _unit_folder(env: Mapping[str, str]) -> Path:
    """Where systemd looks for the user's units. It may not know this XDG_CONFIG_HOME."""
    searched = _systemctl("show", "--property=UnitPath", "--value").split()
    folder = config_home(env) / "systemd" / "user"
    return folder if str(folder) in searched else Path.home() / ".config" / "systemd" / "user"


def _runs_without_a_session() -> bool:
    try:
        result = _call("loginctl", "show-user", str(os.getuid()), "--property=Linger", "--value")
    except ScheduleError:
        return False
    return result.stdout.strip() == "yes"


def _properties(unit: str, *names: str) -> dict[str, str]:
    output = _systemctl("show", unit, f"--property={','.join(names)}")
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def _systemctl(*arguments: str) -> str:
    result = _call("systemctl", "--user", *arguments)
    if result.returncode != 0:
        command = " ".join(arguments)
        raise ScheduleError(f"systemd did not accept `systemctl --user {command}`")
    return result.stdout


def _call(*command: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    except FileNotFoundError:
        raise ScheduleError("this needs Linux with systemd; use cron instead") from None
    except subprocess.TimeoutExpired:
        raise ScheduleError("systemd took too long to answer") from None
