"""The four core functions as LLM tools: JSON schemas, argument validation, execution, logging.

The model only *asks* for a tool: it returns a tool name and an `arguments` string. This module
decides what really runs:

1. validate_tool_args() parses the string with json.loads and checks it against the schema
   (known tool, JSON object, no extra keys, required keys, types, enum values);
2. execute_tool() runs the Python function and never raises: any problem becomes
   {"error": ..., "hint": ...}, which goes back to the model so it can fix its next call;
3. log_tool_call() appends one line per call to logs/tool_calls.jsonl (gitignored).

Lessons from HW4 used here: the text next to each parameter matters most, so the descriptions
say exactly when to send a value and when to leave it out; tricky cases (city spellings, policy
windows, dates) are handled in code, not left to the model.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config
from .core import ACTIONS, DELIVERIES, FUNCTIONS, MODULES

LOG_PATH = config.ROOT / "logs" / "tool_calls.jsonl"
MAX_ARGUMENT_CHARS = 2000  # a tool call with a longer arguments string is refused before parsing


def _function(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


_DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}
_SESSION_ID = {
    "type": "string",
    "description": "Session id exactly as returned by find_test_sessions or given by the user, "
                   "e.g. \"ALA-1212-CD\". Never invent an id: if you do not know it, call "
                   "find_test_sessions first.",
}

TOOL_SCHEMAS: list[dict] = [
    _function(
        "find_test_sessions",
        "List IELTS test sessions of the test centre in one city, with free seats, registration "
        "deadline and status (open, full or registration_closed). Use it for every question about "
        "dates, availability or deadlines. Only Almaty, Astana and Shymkent have sessions; for any "
        "other city the tool returns an error with the list of available cities, so do not guess.",
        {
            "city": {
                "type": "string",
                "description": "City as the user wrote it, in any language or spelling: "
                               "\"Алматы\", \"Almaty\", \"Нур-Султан\", \"Астанаға\" all work. "
                               "Do not translate or correct it yourself.",
            },
            "module": {
                "type": "string", "enum": list(MODULES),
                "description": "Only if the user named the module. Leave it out to list both.",
            },
            "delivery": {
                "type": "string", "enum": list(DELIVERIES),
                "description": "Only if the user named computer or paper. Leave it out to list both.",
            },
            "date_from": {**_DATE, "description": "First day of the period, YYYY-MM-DD. For a month "
                                                  "the user named, the 1st of that month. Leave it "
                                                  "out if the user gave no period."},
            "date_to": {**_DATE, "description": "Last day of the period, YYYY-MM-DD, e.g. the last "
                                                "day of the named month. Leave it out if the user "
                                                "gave no period."},
        },
        ["city"],
    ),
    _function(
        "calculate_change_fee",
        "Exact fee of moving (transfer) or refund of cancelling (cancel) a booked session, from "
        "the number of days left before the test. Use it for every question about the cost of a "
        "transfer or a cancellation. Do not compute fees or days yourself.",
        {
            "session_id": _SESSION_ID,
            "action": {
                "type": "string", "enum": list(ACTIONS),
                "description": "transfer = move the test to another date; cancel = cancel it and "
                               "get a refund.",
            },
            "request_date": {**_DATE, "description": "Day of the transfer or cancellation, "
                                                     "YYYY-MM-DD. Leave it out when the user means "
                                                     "today or gives no day."},
        },
        ["session_id", "action"],
    ),
    _function(
        "search_policy",
        "Search the centre's policy handbook (ID documents, what to bring, arrival time, late "
        "arrival, transfers, cancellations, medical cases, results, Enquiry on Results, One Skill "
        "Retake, special arrangements). Returns the best matching sections with their ids. Use it "
        "for every question about rules.",
        {
            "query": {
                "type": "string",
                "description": "A few English key words, ALWAYS in English, even when the user "
                               "writes in Kazakh or Russian: the handbook is in English. Example: "
                               "\"ID documents test day passport copy\".",
            },
            "top_k": {
                "type": "integer", "minimum": 1, "maximum": 5,
                "description": "How many sections to return, 1 to 5. Leave it out for 3.",
            },
        },
        ["query"],
    ),
    _function(
        "estimate_results_date",
        "Date when the results of one session are available online (computer: 3 days after the "
        "test, paper: 13 days). Use it for questions about when results come.",
        {"session_id": _SESSION_ID},
        ["session_id"],
    ),
]

SCHEMAS_BY_NAME = {s["function"]["name"]: s["function"]["parameters"] for s in TOOL_SCHEMAS}
assert set(SCHEMAS_BY_NAME) == set(FUNCTIONS), "every core function must have a schema"

_JSON_TYPES = {"string": str, "integer": int}


def validate_tool_args(name: Any, raw_arguments: Any) -> tuple[dict | None, dict | None]:
    """Check a tool call from the model before anything runs.

    Returns (arguments, None) when the call is valid, otherwise (None, error object). The error
    object is sent back to the model as the tool result.
    """
    if name not in SCHEMAS_BY_NAME:
        return None, {"error": f"Unknown tool '{name}'.", "available_tools": sorted(SCHEMAS_BY_NAME)}
    if raw_arguments is None or raw_arguments == "":
        raw_arguments = "{}"
    if not isinstance(raw_arguments, str):
        return None, {"error": "Tool arguments must be a JSON string."}
    if len(raw_arguments) > MAX_ARGUMENT_CHARS:
        return None, {"error": f"Tool arguments are longer than {MAX_ARGUMENT_CHARS} characters."}
    try:
        args = json.loads(raw_arguments)
    except json.JSONDecodeError as e:
        return None, {"error": f"Tool arguments are not valid JSON: {e.msg}."}
    if not isinstance(args, dict):
        return None, {"error": "Tool arguments must be a JSON object."}

    schema = SCHEMAS_BY_NAME[name]
    props = schema["properties"]
    extra = sorted(set(args) - set(props))
    if extra:
        return None, {"error": f"Unexpected argument(s) for {name}: {', '.join(extra)}.",
                      "allowed_arguments": sorted(props)}
    missing = [k for k in schema["required"] if args.get(k) is None]
    if missing:
        return None, {"error": f"Missing required argument(s) for {name}: {', '.join(missing)}."}

    for key, value in list(args.items()):
        if value is None:  # an explicit null means "not given"
            del args[key]
            continue
        spec = props[key]
        expected = _JSON_TYPES[spec["type"]]
        if isinstance(value, bool) or not isinstance(value, expected):
            return None, {"error": f"Argument '{key}' must be {'an integer' if spec['type'] == 'integer' else 'a string'}."}
        if "enum" in spec and value.strip().lower() not in spec["enum"]:
            return None, {"error": f"Argument '{key}' must be one of: {', '.join(spec['enum'])}."}
    return args, None


def execute_tool(name: Any, raw_arguments: Any) -> dict:
    """Validate and run one tool call. Never raises."""
    args, error = validate_tool_args(name, raw_arguments)
    if error:
        return error
    try:
        return FUNCTIONS[name](**args)
    except Exception as e:  # a bug in a tool must not crash the agent; the model gets a message
        return {"error": f"The tool {name} failed ({type(e).__name__}).",
                "hint": "Tell the user the information is not available right now and suggest "
                        "contacting the centre."}


def log_tool_call(record: dict, path: Path | None = None) -> None:
    """Append one tool call to the JSONL log. Logging problems never stop the agent."""
    path = Path(path or LOG_PATH)
    line = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), **record}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


def run_tool_call(call, *, request_id: str, round_no: int, log_path: Path | None = None) -> dict:
    """Execute one ToolCall from the model, log it, and return the trace entry."""
    start = time.perf_counter()
    result = execute_tool(call.name, call.arguments)
    entry = {"request_id": request_id, "round": round_no, "id": call.id, "tool": call.name,
             "arguments": call.arguments, "ok": "error" not in result, "result": result,
             "seconds": round(time.perf_counter() - start, 6)}
    log_tool_call(entry, log_path)
    return entry
