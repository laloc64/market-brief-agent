"""The agent loop: Claude asks for tools, this program runs them and returns the results."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import anthropic
from anthropic.types import Message
from funding_scanner.report import DISCLAIMER

from .prompts import SYSTEM_PROMPT, user_prompt
from .tools import TOOLS, Toolbox

DEFAULT_MODEL = "claude-sonnet-5-6"
MAX_TURNS = 8
MAX_TOKENS_PER_TURN = 16_000
# Input and output of all turns together. A normal brief uses a small part of it.
TOKEN_BUDGET = 150_000


class AgentError(Exception):
    """The agent did not finish a report. The message is short and safe to print or send."""


class ClaudeClient(Protocol):
    """The part of ``anthropic.Anthropic`` the loop uses."""

    @property
    def messages(self) -> Any: ...


@dataclass(frozen=True)
class AgentRun:
    """A finished report, the tool results behind it and what it took to write it."""

    report: str
    tool_results: list[str]
    turns: int
    input_tokens: int  # includes cached_tokens
    cached_tokens: int
    output_tokens: int


def run_agent(
    client: ClaudeClient, toolbox: Toolbox, now: datetime, hours: int, model: str = DEFAULT_MODEL
) -> AgentRun:
    """Let the model call tools until it writes the report. Raise ``AgentError`` otherwise."""
    # The history only grows: the API rejects thinking blocks if earlier messages change.
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_prompt(now, hours)}]
    tool_results: list[str] = []
    input_tokens = cached_tokens = output_tokens = 0

    for turn in range(1, MAX_TURNS + 1):
        response = _ask(client, model, messages)
        usage = response.usage
        cached = usage.cache_read_input_tokens or 0
        cached_tokens += cached
        input_tokens += usage.input_tokens + (usage.cache_creation_input_tokens or 0) + cached
        output_tokens += usage.output_tokens

        if response.stop_reason == "end_turn":
            return AgentRun(
                report=_final_report(response, tool_results),
                tool_results=tool_results,
                turns=turn,
                input_tokens=input_tokens,
                cached_tokens=cached_tokens,
                output_tokens=output_tokens,
            )
        if response.stop_reason != "tool_use":
            # For example max_tokens or refusal: the text is cut and its tool calls must not run.
            raise AgentError(f"the model stopped before finishing ({response.stop_reason})")
        if input_tokens + output_tokens >= TOKEN_BUDGET:
            raise AgentError(f"the agent used its budget of {TOKEN_BUDGET} tokens")

        # Thinking blocks go back unchanged with the rest of the turn.
        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": _run_tools(toolbox, response, tool_results)})

    raise AgentError(f"the agent did not finish in {MAX_TURNS} turns")


def _ask(client: ClaudeClient, model: str, messages: list[dict[str, Any]]) -> Message:
    try:
        return client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS_PER_TURN,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            tool_choice={"type": "auto"},
            cache_control={"type": "ephemeral"},
            messages=messages,
        )
    except anthropic.APIError as exc:
        # The original error can quote the API's answer or the request, which carries the key.
        raise AgentError(_api_reason(exc, model)) from None


_API_REASONS = {
    400: "the Claude API refused the request: check your credits and spend limit in the Console",
    401: "the Claude API rejected the API key",
    402: "the Claude API reports a billing problem: check your credits in the Console",
    403: "the API key has no permission for this request: check its workspace in the Console",
    429: "the Claude API limit was reached: try again later or check your spend limit",
}


def _api_reason(exc: anthropic.APIError, model: str) -> str:
    if isinstance(exc, anthropic.APITimeoutError):
        return "the Claude API took too long to answer"
    if isinstance(exc, anthropic.APIConnectionError):
        return "could not connect to the Claude API"
    if not isinstance(exc, anthropic.APIStatusError):
        return "the Claude API gave an answer that could not be read"
    if exc.status_code == 404:
        return f"the Claude API does not know the model {model!r}"
    if exc.status_code >= 500:
        return f"the Claude API is having problems (HTTP {exc.status_code}): try again later"
    unknown = f"the Claude API returned an error (HTTP {exc.status_code})"
    return _API_REASONS.get(exc.status_code, unknown)


def _run_tools(
    toolbox: Toolbox, response: Message, tool_results: list[str]
) -> list[dict[str, Any]]:
    """Run every tool call of one turn and record the successful results as evidence."""
    blocks = []
    for call in response.content:
        if call.type != "tool_use":
            continue
        result = toolbox.run(call.name, call.input)
        if not result.is_error:
            tool_results.append(result.content)
        blocks.append(
            {
                "type": "tool_result",
                "tool_use_id": call.id,
                "content": result.content,
                "is_error": result.is_error,
            }
        )
    if not blocks:
        raise AgentError("the model asked for a tool without naming one")
    return blocks


def _final_report(response: Message, tool_results: list[str]) -> str:
    text = "".join(block.text for block in response.content if block.type == "text").strip()
    if not text:
        raise AgentError("the model returned an empty report")
    if not tool_results:
        raise AgentError("the model wrote a report without reading any data")
    return f"{text}\n\n_{DISCLAIMER}_\n"
