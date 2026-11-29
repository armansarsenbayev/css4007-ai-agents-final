"""The agent: the model chooses tools, the application runs them, the model answers.

Week 13 version, one tool round:

    user question
      -> model call 1 with the 4 tool schemas: the model decides
           a) no tool needed  -> its reply is the final JSON answer
           b) tool_calls      -> every call is validated, executed and logged,
                                 each result goes back as a "tool" message with the same id
      -> model call 2 (only after b), no tools, JSON response format: the final answer
      -> validate_answer(): JSON fields, language, tools_used, grounding of facts and sources

The model may request several tools at once in call 1 (parallel tool calls). Chaining (use the
result of one tool to choose the next, e.g. find a session id and then its results date) needs
more rounds; that is the week 14 loop with a round limit.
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
from .model_client import ModelReply, complete
from .prompts import system_prompt_v2
from .tools import TOOL_SCHEMAS, run_tool_call


@dataclass
class AgentResult:
    answer: dict                       # validated answer, or the fallback with needs_human = true
    errors: list[str]                  # validation problems (empty = answer accepted)
    trace: list[dict] = field(default_factory=list)   # one entry per tool call
    model_calls: int = 0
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


def run_agent(question: str, *, client=None, settings: config.Settings | None = None,
              today: date | None = None, log_path: Path | None = None,
              complete_fn: Callable[..., ModelReply] = complete) -> AgentResult:
    """Answer one question. Raises ModelError only if the model itself cannot be called."""
    request_id = uuid.uuid4().hex[:12]
    start = time.perf_counter()
    result = AgentResult(answer={}, errors=[], request_id=request_id)
    messages: list[dict] = [
        {"role": "system", "content": system_prompt_v2(today)},
        {"role": "user", "content": question},
    ]

    def call_model(**kwargs) -> ModelReply:
        reply = complete_fn(messages, client=client, settings=settings, **kwargs)
        result.model_calls += 1
        result.input_tokens += reply.input_tokens
        result.output_tokens += reply.output_tokens
        result.model = reply.model
        return reply

    reply = call_model(tools=TOOL_SCHEMAS)
    final_text = reply.text or ""

    if reply.tool_calls:
        messages.append(reply.as_message())  # the assistant message with its tool_calls, unchanged
        for call in reply.tool_calls:
            entry = run_tool_call(call, request_id=request_id, round_no=1, log_path=log_path)
            result.trace.append(entry)
            messages.append({"role": "tool", "tool_call_id": call.id,
                             "content": json.dumps(entry["result"], ensure_ascii=False)})
        final = call_model(response_format={"type": "json_object"})
        final_text = final.text or ""

    tool_results = [{"tool": t["tool"], "result": t["result"]} for t in result.trace]
    check = validate_answer(final_text, tool_results, question)
    result.answer, result.errors = check.answer, check.errors
    result.seconds = round(time.perf_counter() - start, 3)
    return result
