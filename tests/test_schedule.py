import subprocess
import sys

import pytest
from conftest import API_KEY, BOT_TOKEN, assert_no_secrets

from market_brief.cli import main
from market_brief.config import config_path, save_file

NEXT = "Sun 2026-12-27 08:10:00 -05"
SETTINGS = {
    "anthropic_api_key": API_KEY,
    "telegram.bot_token": BOT_TOKEN,
    "telegram.chat_id": "42",
}


class Systemd:
    """A simulated systemd: records every command and answers the few it knows."""

    def __init__(self, home):
        self.folder = home / ".config" / "systemd" / "user"
        self.searched = [self.folder]
        self.commands = []
        self.active = False
        self.linger = "yes"
        self.last = {}
        self.refused = None

    def run(self, command, **options):
        assert options["timeout"] and options["capture_output"]
        self.commands.append(" ".join(command))
        if command[0] == "loginctl":
            return self._answer(command, self.linger)
        assert command[:2] == ("systemctl", "--user")
        action = command[2]
        if action == self.refused:
            return subprocess.CompletedProcess(command, 1, "", "raw systemd details")
        if action in ("enable", "disable"):
            # The unit files must be there when systemd reads them.
            assert (self.folder / "market-brief.timer").exists()
            self.active = action == "enable"
        if "--property=UnitPath" in command:
            return self._answer(command, " ".join(map(str, self.searched)))
        if action == "show" and command[3] == "market-brief.timer":
            state = "active" if self.active else "inactive"
            answer = f"ActiveState={state}\nNextElapseUSecRealtime={NEXT if self.active else ''}"
            return self._answer(command, answer)
        if action == "show":
            return self._answer(command, "\n".join(f"{k}={v}" for k, v in self.last.items()))
        return self._answer(command, "")

    def _answer(self, command, output):
        return subprocess.CompletedProcess(command, 0, f"{output}\n", "")

    @property
    def changes(self):
        reads = ("systemctl --user show", "loginctl")
        return [command for command in self.commands if not command.startswith(reads)]


@pytest.fixture
def systemd(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    fake = Systemd(tmp_path)
    monkeypatch.setattr(subprocess, "run", fake.run)
    return fake


@pytest.fixture
def schedule(systemd, db_path, tmp_path, monkeypatch, capsys):
    """Run ``market-brief schedule`` with every setting saved in the file."""
    monkeypatch.chdir(tmp_path)
    save_file(config_path({}), {**SETTINGS, "db": str(db_path)})

    def command(*options, env=None):
        code = main(["schedule", *options], env or {})
        output = capsys.readouterr()
        command.out, command.err = output.out, output.err
        units = [path.read_text(encoding="utf-8") for path in systemd.folder.glob("*")]
        assert_no_secrets(output.out, output.err, *units, *systemd.commands)
        return code

    return command


def unit(systemd, kind):
    return (systemd.folder / f"market-brief.{kind}").read_text(encoding="utf-8").splitlines()


def test_the_timer_runs_every_day_at_the_local_time(schedule, systemd):
    assert schedule("--time", "08:10") == 0
    timer = unit(systemd, "timer")
    assert "OnCalendar=*-*-* 08:10:00" in timer
    assert "Persistent=true" in timer
    assert "WantedBy=timers.target" in timer
    assert "every day at 08:10, local time" in schedule.out
    assert f"Next run: {NEXT}" in schedule.out


def test_the_service_sends_the_report_from_this_folder(schedule, systemd, tmp_path):
    schedule("--time", "08:10")
    service = unit(systemd, "service")
    assert f'ExecStart="{sys.executable}" -P -m market_brief run --send' in service
    assert f"WorkingDirectory={tmp_path}" in service
    assert "Type=oneshot" in service
    assert not any(line.startswith("Environment") for line in service)
    assert str(tmp_path / "reports") in schedule.out


def test_the_old_time_is_forgotten_before_the_timer_starts(schedule, systemd):
    schedule("--time", "08:10")
    assert systemd.changes == [
        "systemctl --user daemon-reload",
        "systemctl --user stop market-brief.timer",
        "systemctl --user clean --what=state market-brief.timer",
        "systemctl --user enable --now market-brief.timer",
    ]


def test_a_new_time_replaces_the_old_one(schedule, systemd):
    schedule("--time", "08:10")
    assert schedule("--time", "9:05") == 0
    assert "OnCalendar=*-*-* 09:05:00" in unit(systemd, "timer")
    assert len(list(systemd.folder.iterdir())) == 2


@pytest.mark.parametrize("time", ["24:00", "8", "08:60", "8:5", "08:10:00", "morning", "-1:00"])
def test_a_wrong_time_is_a_usage_error(schedule, systemd, time, capsys):
    with pytest.raises(SystemExit) as error:
        schedule(f"--time={time}")
    assert error.value.code == 2
    assert "from 00:00 to 23:59" in capsys.readouterr().err
    assert systemd.commands == []


@pytest.mark.parametrize("options", [[], ["--off", "--status"], ["--time", "08:10", "--off"]])
def test_exactly_one_action_is_needed(schedule, options):
    with pytest.raises(SystemExit) as error:
        schedule(*options)
    assert error.value.code == 2


@pytest.mark.parametrize(
    ("key", "message"),
    [
        ("anthropic_api_key", "the Claude API key is not saved"),
        ("telegram.bot_token", "no channel is ready"),
        ("db", "cannot open"),
    ],
)
def test_the_saved_settings_must_be_enough(schedule, systemd, db_path, key, message):
    settings = {**SETTINGS, "db": str(db_path)}
    del settings[key]
    save_file(config_path({}), settings)
    # The variables of this terminal do not count: the timer cannot see them.
    env = {
        "ANTHROPIC_API_KEY": API_KEY,
        "TELEGRAM_BOT_TOKEN": BOT_TOKEN,
        "MARKET_BRIEF_DB": str(db_path),
    }
    assert schedule("--time", "08:10", env=env) == 1
    assert message in schedule.err
    assert "does not see the variables" in schedule.err
    assert systemd.changes == []
    assert not systemd.folder.exists()


def test_special_characters_in_paths_are_escaped(schedule, systemd, tmp_path, monkeypatch):
    folder = tmp_path / "my 100% $folder"
    folder.mkdir()
    monkeypatch.chdir(folder)
    monkeypatch.setattr(sys, "executable", '/opt/my "100%" $env/python')
    schedule("--time", "08:10")
    service = unit(systemd, "service")
    # systemd reads %% as % everywhere, and $$ as $ only in commands.
    assert f"WorkingDirectory={tmp_path}/my 100%% $folder" in service
    command = r'ExecStart="/opt/my \"100%%\" $$env/python" -P -m market_brief run --send'
    assert command in service


def test_a_custom_configuration_folder_reaches_the_service(schedule, systemd, db_path, tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    save_file(config_path(env), {**SETTINGS, "db": str(db_path)})
    assert schedule("--time", "08:10", env=env) == 0
    # This systemd does not search in the custom folder, so the units go where it does.
    assert f'Environment="XDG_CONFIG_HOME={tmp_path / "xdg"}"' in unit(systemd, "service")


def test_the_units_follow_the_folder_that_systemd_searches(schedule, systemd, db_path, tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    save_file(config_path(env), {**SETTINGS, "db": str(db_path)})
    systemd.folder = tmp_path / "xdg" / "systemd" / "user"
    systemd.searched = [systemd.folder]
    assert schedule("--time", "08:10", env=env) == 0
    assert len(list(systemd.folder.iterdir())) == 2


@pytest.mark.parametrize("options", [["--time", "08:10"], ["--off"]])
def test_units_of_someone_else_are_not_touched(schedule, systemd, options):
    systemd.folder.mkdir(parents=True)
    foreign = systemd.folder / "market-brief.service"
    foreign.write_text("[Service]\nExecStart=/bin/true\n", encoding="utf-8")
    assert schedule(*options) == 1
    assert "was not written by this program" in schedule.err
    assert foreign.read_text(encoding="utf-8") == "[Service]\nExecStart=/bin/true\n"
    assert systemd.changes == []


def test_off_removes_only_its_own_files(schedule, systemd, db_path):
    schedule("--time", "08:10")
    other = systemd.folder / "funding-scanner.timer"
    other.write_text("[Timer]\n", encoding="utf-8")
    systemd.commands.clear()
    assert schedule("--off") == 0
    assert list(systemd.folder.iterdir()) == [other]
    assert systemd.changes == [
        "systemctl --user disable --now market-brief.timer",
        "systemctl --user clean --what=state market-brief.timer",
        "systemctl --user daemon-reload",
    ]
    assert config_path({}).exists()
    assert "no longer scheduled" in schedule.out


def test_off_without_a_timer_does_nothing(schedule, systemd):
    assert schedule("--off") == 0
    assert "Nothing was scheduled" in schedule.out
    assert systemd.changes == []


def test_status_without_a_timer(schedule):
    assert schedule("--status") == 1
    assert "Nothing is scheduled" in schedule.out


@pytest.mark.parametrize(
    ("result", "shown"),
    [("success", "(ok)"), ("exit-code", "(failed, see `journalctl --user -u market-brief")],
)
def test_status_shows_the_next_and_the_last_run(schedule, systemd, result, shown):
    schedule("--time", "08:10")
    assert "Last run" not in schedule.out
    systemd.last = {"Result": result, "ExecMainExitTimestamp": "Sat 2026-12-26 08:10:31 -05"}
    assert schedule("--status") == 0
    assert schedule.out.splitlines()[0] == f"Next run: {NEXT}"
    assert f"Last run: Sat 2026-12-26 08:10:31 -05 {shown}" in schedule.out


@pytest.mark.parametrize(("linger", "explained"), [("yes", False), ("no", True)])
def test_lingering_is_explained_only_if_it_is_off(schedule, systemd, linger, explained):
    systemd.linger = linger
    for options in (["--time", "08:10"], ["--status"]):
        assert schedule(*options) == 0
        assert ("loginctl enable-linger" in schedule.out) is explained
    # The program explains it but never enables it.
    assert not any("enable-linger" in command for command in systemd.commands)


def test_a_systemd_error_is_short(schedule, systemd):
    systemd.refused = "enable"
    assert schedule("--time", "08:10") == 1
    assert "did not accept `systemctl --user enable --now market-brief.timer`" in schedule.err
    assert "raw systemd details" not in schedule.out + schedule.err


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (FileNotFoundError("systemctl"), "needs Linux with systemd"),
        (subprocess.TimeoutExpired("systemctl", 60), "too long"),
    ],
)
def test_a_computer_without_systemd_is_explained(schedule, monkeypatch, error, message):
    def failing(*args, **options):
        raise error

    monkeypatch.setattr(subprocess, "run", failing)
    assert schedule("--time", "08:10") == 1
    assert message in schedule.err


def test_the_real_systemd_is_out_of_reach():
    with pytest.raises(AssertionError, match="must not run other programs"):
        subprocess.run(["true"])
