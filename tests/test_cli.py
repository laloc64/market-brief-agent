import sqlite3

import pytest
from conftest import (
    API_KEY,
    BOT_TOKEN,
    NOW,
    FakeClient,
    assert_no_secrets,
    reply,
    text,
    tool_use,
)

from market_brief import channels
from market_brief.cli import main, make_client
from market_brief.config import save_file

SECRET = "sk-ant-secret"
TELEGRAM = {"TELEGRAM_BOT_TOKEN": BOT_TOKEN, "TELEGRAM_CHAT_ID": "42"}
GOOD = "# Brief\n\nBTC on binanceusdm pays 10.95% with $5,120,000,000 of open interest."
BAD = "# Brief\n\nBTC pays 10.95% and ETH pays 77.7%."


@pytest.fixture(autouse=True)
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def run(db_path, telegram):
    """Run ``market-brief run`` on the sample database, recording what goes to Telegram."""

    def command(*options, env=None, client=None):
        return main(
            ["run", "--db", str(db_path), *options],
            env=env or {},
            client_factory=lambda key: client,
            now=NOW,
        )

    command.sent = telegram
    return command


def writes(report):
    return FakeClient(
        reply("tool_use", tool_use("get_latest_snapshot", {})), reply("end_turn", text(report))
    )


def test_offline_run_writes_a_fully_verified_report(run, workdir, capsys):
    assert run("--offline") == 0
    report = (workdir / "reports" / "2026-12-10.md").read_text(encoding="utf-8")
    footer = report.splitlines()[-1]
    verified, total = footer.removeprefix("Verified figures: ").split("/")
    assert verified == total
    assert int(total) > 50
    assert f"reports/2026-12-10.md (verified figures: {total}/{total})" in capsys.readouterr().out
    assert run.sent == []


def test_offline_run_needs_no_key_and_creates_no_client(db_path):
    def forbidden(key):
        raise AssertionError("offline mode must not create a client")

    argv = ["run", "--db", str(db_path), "--offline"]
    assert main(argv, env={}, client_factory=forbidden, now=NOW) == 0


def test_agent_run_writes_a_verified_report(run, workdir, capsys):
    client = writes(GOOD)
    assert run("--out", "brief.md", env={"ANTHROPIC_API_KEY": SECRET}, client=client) == 0
    report = (workdir / "brief.md").read_text(encoding="utf-8")
    assert report.startswith(GOOD)
    assert report.endswith("\n\nVerified figures: 2/2\n")
    output = capsys.readouterr()
    assert "claude-sonnet-5-6: 2 turns, 200 input tokens" in output.err
    assert SECRET not in output.out + output.err + report


def test_the_model_comes_from_the_environment(run):
    client = writes(GOOD)
    env = {"ANTHROPIC_API_KEY": SECRET, "MARKET_BRIEF_MODEL": "claude-other"}
    assert run(env=env, client=client) == 0
    assert client.requests[0]["model"] == "claude-other"


@pytest.fixture
def saved(db_path, tmp_path):
    """An environment that has only a configuration file, with every setting."""
    save_file(
        tmp_path / "xdg" / "market-brief" / "config.toml",
        {
            "db": str(db_path),
            "anthropic_api_key": API_KEY,
            "model": "claude-saved",
            "telegram.bot_token": BOT_TOKEN,
            "telegram.chat_id": "42",
        },
    )
    return {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}


def test_run_works_with_only_the_configuration_file(saved, telegram, capsys):
    client, keys = writes(GOOD), []
    code = main(
        ["run", "--telegram"],
        env=saved,
        client_factory=lambda key: keys.append(key) or client,
        now=NOW,
    )
    assert code == 0
    assert keys == [API_KEY]
    assert client.requests[0]["model"] == "claude-saved"
    assert [message[:2] for message in telegram] == [(BOT_TOKEN, "42")]
    output = capsys.readouterr()
    assert_no_secrets(output.out, output.err, telegram[0][2])


def test_the_environment_wins_over_the_configuration_file(saved):
    client, keys = writes(GOOD), []
    env = {**saved, "ANTHROPIC_API_KEY": SECRET, "MARKET_BRIEF_MODEL": "claude-env"}
    assert main(["run"], env, lambda key: keys.append(key) or client, now=NOW) == 0
    assert keys == [SECRET]
    assert client.requests[0]["model"] == "claude-env"


def test_the_db_option_wins_over_everything(saved, capsys):
    env = {**saved, "MARKET_BRIEF_DB": "from-env.db"}
    assert main(["tools", "--db", "from-option.db"], env, now=NOW) == 1
    assert "cannot open from-option.db" in capsys.readouterr().err


def test_a_broken_configuration_file_is_a_usage_error(tmp_path, capsys):
    path = tmp_path / "market-brief" / "config.toml"
    path.parent.mkdir()
    path.write_text(f"anthropic_api_key = {API_KEY}\n", encoding="utf-8")
    assert main(["run", "--offline"], env={"XDG_CONFIG_HOME": str(tmp_path)}, now=NOW) == 2
    output = capsys.readouterr()
    assert "not valid TOML (line 1)" in output.err
    assert_no_secrets(output.out, output.err)


def test_the_key_only_goes_to_the_claude_api(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://example.invalid")
    client = make_client(API_KEY)
    assert client.base_url.host == "api.anthropic.com"
    assert client.base_url.scheme == "https"


def test_an_invented_figure_fails_the_run(run, workdir, capsys):
    env = {"ANTHROPIC_API_KEY": SECRET, **TELEGRAM}
    assert run("--telegram", env=env, client=writes(BAD)) == 1
    assert [path.name for path in (workdir / "reports").iterdir()] == ["2026-12-10.unverified.md"]
    saved = (workdir / "reports" / "2026-12-10.unverified.md").read_text(encoding="utf-8")
    assert saved.endswith("Verified figures: 1/2\n")
    assert "not found in the tool results: 77.7%" in capsys.readouterr().err
    assert run.sent == []


def test_an_agent_error_writes_no_report(run, workdir, capsys):
    client = FakeClient(reply("refusal"))
    assert run(env={"ANTHROPIC_API_KEY": SECRET}, client=client) == 1
    assert "stopped before finishing (refusal)" in capsys.readouterr().err
    assert not (workdir / "reports").exists()


def test_a_missing_key_is_a_usage_error(run, capsys):
    assert run(env={"ANTHROPIC_API_KEY": "  "}) == 2
    assert "there is no Claude API key" in capsys.readouterr().err


def test_telegram_receives_the_verified_report(run, workdir):
    assert run("--offline", "--telegram", env=TELEGRAM) == 0
    assert {(token, chat) for token, chat, _ in run.sent} == {(BOT_TOKEN, "42")}
    received = "\n".join(message for _, _, message in run.sent)
    assert received.splitlines()[-1].startswith("Verified figures: ")
    assert all(len(message) <= 4096 for _, _, message in run.sent)


def test_telegram_without_credentials_stops_before_any_work(run, workdir, capsys):
    assert run("--telegram", env={"ANTHROPIC_API_KEY": SECRET}) == 2
    error = capsys.readouterr().err
    assert "telegram.bot_token is not set; telegram.chat_id is not set" in error
    assert "market-brief setup" in error
    assert not (workdir / "reports").exists()


def test_a_telegram_failure_keeps_the_report_and_hides_the_token(run, workdir, capsys, monkeypatch):
    def failing(token, chat_id, message):
        raise OSError(f"https://api.telegram.org/bot{token}/sendMessage failed")

    monkeypatch.setattr(channels, "send_telegram", failing)
    assert run("--offline", "--telegram", env=TELEGRAM) == 1
    assert (workdir / "reports" / "2026-12-10.md").exists()
    output = capsys.readouterr()
    assert "not sent to Telegram: could not connect" in output.err
    assert_no_secrets(output.out, output.err)


def test_the_report_cannot_replace_the_database(run, db_path, capsys):
    before = db_path.read_bytes()
    assert run("--offline", "--out", str(db_path)) == 2
    assert "cannot be the database" in capsys.readouterr().err
    assert db_path.read_bytes() == before


def test_a_missing_database_is_reported(capsys):
    assert main(["run", "--db", "none.db", "--offline"], env={}, now=NOW) == 1
    assert "cannot open none.db" in capsys.readouterr().err


@pytest.mark.parametrize("hours", ["0", "169", "-1", "1.5", "day"])
def test_invalid_hours_are_a_usage_error(run, hours, capsys):
    with pytest.raises(SystemExit) as error:
        run("--offline", f"--hours={hours}")
    assert error.value.code == 2
    assert "from 1 to 168" in capsys.readouterr().err


def test_hours_reach_the_report(run, workdir):
    assert run("--offline", "--hours", "48") == 0
    report = (workdir / "reports" / "2026-12-10.md").read_text(encoding="utf-8")
    assert "## Funding over the last 48 hours" in report
    assert "| BTC | okx | 3 |" in report


def test_tools_prints_every_tool(db_path, capsys):
    assert main(["tools", "--db", str(db_path)], env={}, now=NOW) == 0
    output = capsys.readouterr().out
    assert [line.split()[1] for line in output.splitlines() if line.startswith("## ")] == [
        "get_latest_snapshot",
        "get_funding_history",
        "get_funding_history",
        "get_funding_history",
        "get_top_opportunities",
        "get_data_health",
    ]
    assert '"apr_pct": "10.95"' in output


def test_tools_shows_errors_and_exits_with_one(db_path, capsys):
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE snapshots SET funding_rate = 'oops' WHERE id = 36")
    conn.close()
    assert main(["tools", "--db", str(db_path)], env={}, now=NOW) == 1
    output = capsys.readouterr().out
    assert "error: get_latest_snapshot could not read the data" in output
    assert '"hash_chain_intact": false' in output
