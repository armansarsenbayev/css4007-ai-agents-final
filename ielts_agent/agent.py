"""The agent: the model chooses tools, the application runs them, the model answers.

Week 14 version, a bounded multi-round loop:

    user question
    round 1..MAX_TOOL_ROUNDS:
        model call with the 4 tool schemas and the JSON response format
          a) no tool calls -> this reply is the final JSON answer       (stop: "answered")
          b) tool calls    -> each call is validated, executed and logged, each result goes
                              back as a "tool" message with the same id; next round
        safety checks after each round:
          - the same call (tool + arguments) is not executed twice; the model gets an error
            that tells it to use the earlier result
          - if every call failed in MAX_FAILED_ROUNDS rounds in a row  (stop: "tool_failures")
    round limit reached                                               (stop: "round_limit")
    -> for tool_failures / round_limit: one last model call WITHOUT tools asks for the final
       JSON answer from the results so far; the answer always gets needs_human = true
    -> validate_answer(): JSON fields, language, tools_used, grounding of facts and sources

The model decides which tool comes next after seeing each result, so chained questions work,
e.g. find_test_sessions (gives the session id) -> estimate_results_date (needs that id).
Nothing in this file chooses a tool by itself.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

from . import config
from .answer import validate_answer
from .model_client import ModelReply, ToolCall, complete
from .prompts import system_prompt_v3
from .tools import TOOL_SCHEMAS, log_tool_call, run_tool_call

JSON_FORMAT = {"type": "json_object"}

STOP_NOTE = {
    "round_limit": "The tool round limit is reached. You cannot call tools any more.",
    "tool_failures": "The tools keep failing. You cannot call tools any more.",
}
STOP_INSTRUCTION = (" Write the final JSON answer now, using only the tool results above. If they do "
                    "not answer the whole question, say what is missing, suggest contacting the "
                    "centre and set needs_human to true.")


@dataclass
class AgentResult:
    answer: dict                       # validated answer, or the fallback with needs_human = true
    errors: list[str]                  # validation problems (empty = answer accepted)
    trace: list[dict] = field(default_factory=list)   # one entry per tool call
    model_calls: int = 0
    rounds: int = 0                    # tool rounds (model replies that asked for tools)
    stop_reason: str = ""              # answered | round_limit | tool_failures
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    request_id: str = ""
    model: str = ""

    @property
    def cost_usd(self) -> float:
        return self.input_tokens * config.PRICE_IN + self.output_tokens * config.PRICE_OUT

    @property
    def tools_called(self) -> list[str]:
        return [t["tool"] for t in self.trace]


def _call_key(call: ToolCall) -> str:
    """Same tool + same arguments (ignoring key order and spaces) = same call."""
    try:
        args = json.dumps(json.loads(call.arguments or "{}"), sort_keys=True, ensure_ascii=False)
    except json.JSONDecodeError:
        args = call.arguments
    return f"{call.name}:{args}"


def _repeated_call_entry(call: ToolCall, *, request_id: str, round_no: int,
                         log_path: Path | None) -> dict:
    result = {"error": f"You already called {call.name} with exactly these arguments.",
              "hint": "Use the earlier result, change the arguments, or write the final answer."}
    entry = {"request_id": request_id, "round": round_no, "id": call.id, "tool": call.name,
             "arguments": call.arguments, "ok": False, "repeated": True, "result": result,
             "seconds": 0.0}
    log_tool_call(entry, log_path)
    return entry


def run_agent(question: str, *, client=None, settings: config.Settings | None = None,
              today: date | None = None, log_path: Path | None = None,
              max_rounds: int = config.MAX_TOOL_ROUNDS,
              max_failed_rounds: int = config.MAX_FAILED_ROUNDS,
              complete_fn: Callable[..., ModelReply] = complete) -> AgentResult:
    """Answer one question. Raises ModelError only if the model itself cannot be called."""
    if max_rounds < 1 or max_failed_rounds < 1:
        raise ValueError("max_rounds and max_failed_rounds must be at least 1")
    request_id = uuid.uuid4().hex[:12]
    start = time.perf_counter()
    result = AgentResult(answer={}, errors=[], request_id=request_id)
    messages: list[dict] = [
        {"role": "system", "content": system_prompt_v3(today, max_rounds)},
        {"role": "user", "content": question},
    ]

    def call_model(**kwargs) -> ModelReply:
        reply = complete_fn(messages, client=client, settings=settings, **kwargs)
        result.model_calls += 1
        result.input_tokens += reply.input_tokens
        result.output_tokens += reply.output_tokens
        result.model = reply.model
        return reply

    seen_calls: set[str] = set()
    failed_rounds_in_a_row = 0
    final_text = ""

    while True:
        reply = call_model(tools=TOOL_SCHEMAS, response_format=JSON_FORMAT)
        if not reply.tool_calls:
            final_text, result.stop_reason = reply.text or "", "answered"
            break

        result.rounds += 1
        messages.append(reply.as_message())  # the assistant message with its tool_calls, unchanged
        round_ok = False
        for call in reply.tool_calls:
            key = _call_key(call)
            if key in seen_calls:
                entry = _repeated_call_entry(call, request_id=request_id, round_no=result.rounds,
                                             log_path=log_path)
            else:
                seen_calls.add(key)
                entry = run_tool_call(call, request_id=request_id, round_no=result.rounds,
                                      log_path=log_path)
            round_ok = round_ok or entry["ok"]
            result.trace.append(entry)
            # every tool_call_id gets exactly one tool message, also when the call failed
            messages.append({"role": "tool", "tool_call_id": call.id,
                             "content": json.dumps(entry["result"], ensure_ascii=False)})

        failed_rounds_in_a_row = 0 if round_ok else failed_rounds_in_a_row + 1
        if failed_rounds_in_a_row >= max_failed_rounds:
            result.stop_reason = "tool_failures"
            break
        if result.rounds >= max_rounds:
            result.stop_reason = "round_limit"
            break

    if result.stop_reason != "answered":
        messages.append({"role": "user", "content": STOP_NOTE[result.stop_reason] + STOP_INSTRUCTION})
        final_text = call_model(response_format=JSON_FORMAT).text or ""

    tool_results = [{"tool": t["tool"], "result": t["result"]} for t in result.trace]
    check = validate_answer(final_text, tool_results, question)
    result.answer, result.errors = check.answer, check.errors
    if result.stop_reason != "answered":
        result.answer["needs_human"] = True  # the agent stopped before it could finish
    result.seconds = round(time.perf_counter() - start, 3)
    return result
