import json
import socket

import anthropic
import httpx2
import pytest
from conftest import API_KEY, NOW, FakeClient, assert_no_secrets, reply, text, tool_use
from funding_scanner.report import DISCLAIMER

from market_brief import agent
from market_brief.agent import DEFAULT_MODEL, MAX_TURNS, AgentError, run_agent
from market_brief.db import ReadOnlyStore
from market_brief.tools import TOOLS, Toolbox

HEALTH = tool_use("get_data_health", {})
FINAL = reply("end_turn", text("# Brief\n\nThe last reading is 0.00 hours old."))


@pytest.fixture
def toolbox(db_path):
    with ReadOnlyStore(db_path) as store:
        yield Toolbox(store, NOW)


def run(client, toolbox, **options):
    return run_agent(client, toolbox, NOW, 24, **options)


def results_sent(client, request=-1):
    message = client.requests[request]["messages"][-1]
    assert message["role"] == "user"
    return message["content"]


def test_a_tool_call_is_answered_and_the_report_returned(toolbox):
    client = FakeClient(reply("tool_use", HEALTH), FINAL)
    outcome = run(client, toolbox)
    assert outcome.report == (f"# Brief\n\nThe last reading is 0.00 hours old.\n\n_{DISCLAIMER}_\n")
    assert outcome.turns == 2
    [block] = results_sent(client)
    assert (block["type"], block["tool_use_id"], block["is_error"]) == (
        "tool_result",
        "toolu_1",
        False,
    )
    assert json.loads(block["content"])["total_rows"] == "36"
    assert outcome.tool_results == [block["content"]]


def test_the_request_has_the_agreed_settings(toolbox):
    client = FakeClient(reply("tool_use", HEALTH), FINAL)
    run(client, toolbox)
    request = client.requests[0]
    assert request["model"] == DEFAULT_MODEL == "claude-sonnet-5-6"
    assert request["tool_choice"] == {"type": "auto"}
    assert request["tools"] == TOOLS
    assert request["max_tokens"] > 0
    [message] = request["messages"]
    assert "2026-12-10" in message["content"]
    assert "24 hours" in message["content"]


def test_the_model_can_be_changed(toolbox):
    client = FakeClient(reply("tool_use", HEALTH), FINAL)
    run(client, toolbox, model="claude-other")
    assert {request["model"] for request in client.requests} == {"claude-other"}


def test_parallel_calls_are_answered_in_one_message(toolbox):
    calls = [
        tool_use("get_funding_history", {"base": base, "hours": 24}, f"toolu_{base}")
        for base in ("BTC", "ETH", "SOL")
    ]
    client = FakeClient(reply("tool_use", text("Reading."), *calls), FINAL)
    outcome = run(client, toolbox)
    blocks = results_sent(client)
    assert [block["tool_use_id"] for block in blocks] == ["toolu_BTC", "toolu_ETH", "toolu_SOL"]
    assert {block["type"] for block in blocks} == {"tool_result"}
    assert len(outcome.tool_results) == 3


def test_the_history_only_grows_and_keeps_thinking_blocks(toolbox):
    thinking = {"type": "thinking", "thinking": "", "signature": "signed"}
    client = FakeClient(
        reply("tool_use", thinking, HEALTH), reply("tool_use", thinking, HEALTH), FINAL
    )
    run(client, toolbox)
    first, second, third = [request["messages"] for request in client.requests]
    assert second[: len(first)] == first
    assert third[: len(second)] == second
    assert [message["role"] for message in third] == [
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
    ]
    assert third[1]["content"][0].signature == "signed"


@pytest.mark.parametrize(
    ("bad_call", "message"),
    [
        (tool_use("get_top_opportunities", {"top_n": 50}), "top_n must be an integer"),
        (tool_use("run_sql", {"query": "DROP TABLE snapshots"}), "unknown tool 'run_sql'"),
    ],
    ids=["invalid input", "unknown tool"],
)
def test_a_failed_call_is_reported_to_the_model_and_the_loop_goes_on(toolbox, bad_call, message):
    client = FakeClient(reply("tool_use", bad_call), reply("tool_use", HEALTH), FINAL)
    outcome = run(client, toolbox)
    [block] = results_sent(client, request=1)
    assert block["is_error"] is True
    assert block["tool_use_id"] == "toolu_1"
    assert message in block["content"]
    # Only successful results count as evidence for the verifier.
    assert len(outcome.tool_results) == 1


def test_the_loop_stops_at_the_turn_limit(toolbox):
    client = FakeClient(*[reply("tool_use", HEALTH)] * (MAX_TURNS + 1))
    with pytest.raises(AgentError, match="did not finish in 8 turns"):
        run(client, toolbox)
    assert len(client.requests) == MAX_TURNS == 8


def test_the_loop_stops_at_the_token_budget(toolbox, monkeypatch):
    monkeypatch.setattr(agent, "TOKEN_BUDGET", 1000)
    costly = reply("tool_use", HEALTH, input_tokens=50, cache_read_input_tokens=500)
    client = FakeClient(costly, costly, FINAL)
    with pytest.raises(AgentError, match="budget of 1000 tokens"):
        run(client, toolbox)
    assert len(client.requests) == 2


def test_token_usage_is_added_up(toolbox):
    client = FakeClient(
        reply("tool_use", HEALTH, input_tokens=5, cache_creation_input_tokens=2000),
        reply("end_turn", text("# Brief"), input_tokens=7, cache_read_input_tokens=2000),
    )
    outcome = run(client, toolbox)
    assert (outcome.input_tokens, outcome.cached_tokens, outcome.output_tokens) == (4012, 2000, 20)


@pytest.mark.parametrize("reason", ["max_tokens", "refusal", "pause_turn"])
def test_other_stop_reasons_never_give_a_partial_report(toolbox, reason):
    client = FakeClient(reply("tool_use", HEALTH), reply(reason, text("# Half a br"), HEALTH))
    with pytest.raises(AgentError, match=reason):
        run(client, toolbox)
    assert len(client.requests) == 2


def test_a_report_without_data_or_text_is_rejected(toolbox):
    with pytest.raises(AgentError, match="without reading any data"):
        run(FakeClient(FINAL), toolbox)
    with pytest.raises(AgentError, match="empty report"):
        run(FakeClient(reply("tool_use", HEALTH), reply("end_turn", text("  "))), toolbox)
    with pytest.raises(AgentError, match="without naming one"):
        run(FakeClient(reply("tool_use", text("Hm."))), toolbox)


REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def api_error(kind, status):
    message = f"raw answer about {API_KEY}"
    return kind(message, response=httpx2.Response(status, request=REQUEST), body=None)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (api_error(anthropic.BadRequestError, 400), "refused the request: check your credits"),
        (api_error(anthropic.AuthenticationError, 401), "rejected the API key"),
        (api_error(anthropic.APIStatusError, 402), "billing problem"),
        (api_error(anthropic.PermissionDeniedError, 403), "no permission"),
        (api_error(anthropic.NotFoundError, 404), "does not know the model 'claude-sonnet-5-6'"),
        (api_error(anthropic.ConflictError, 409), r"returned an error \(HTTP 409\)$"),
        (api_error(anthropic.RateLimitError, 429), "limit was reached"),
        (api_error(anthropic.OverloadedError, 529), r"having problems \(HTTP 529\)"),
        (anthropic.APITimeoutError(REQUEST), "took too long"),
        (
            anthropic.APIConnectionError(message=f"raw header {API_KEY}", request=REQUEST),
            "could not connect to the Claude API$",
        ),
        (
            anthropic.APIError(f"raw answer {API_KEY}", REQUEST, body=None),
            "could not be read",
        ),
    ],
    ids=lambda value: None if isinstance(value, str) else type(value).__name__,
)
def test_api_errors_are_explained_without_secrets_or_raw_answers(toolbox, error, message):
    with pytest.raises(AgentError, match=message) as caught:
        run(FakeClient(error), toolbox)
    assert "raw" not in str(caught.value)
    assert_no_secrets(str(caught.value))
    # A traceback must not show the original error either.
    assert caught.value.__suppress_context__


def test_the_network_is_blocked_in_tests():
    with socket.socket() as connection, pytest.raises(AssertionError, match="network"):
        connection.connect(("127.0.0.1", 9))
