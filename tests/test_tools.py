"""Tool schemas, argument validation, safe execution and logging. No API key needed."""
import json

import pytest

from ielts_agent.core import FUNCTIONS
from ielts_agent.model_client import ToolCall
from ielts_agent.tools import (MAX_ARGUMENT_CHARS, SCHEMAS_BY_NAME, TOOL_SCHEMAS, execute_tool,
                               log_tool_call, run_tool_call, validate_tool_args)


# ------------------------------------------------------------------ schemas

def test_every_core_function_has_one_schema():
    names = [s["function"]["name"] for s in TOOL_SCHEMAS]
    assert sorted(names) == sorted(FUNCTIONS) and len(names) == len(set(names)) == 4


@pytest.mark.parametrize("schema", TOOL_SCHEMAS, ids=lambda s: s["function"]["name"])
def test_schema_shape(schema):
    assert schema["type"] == "function"
    fn = schema["function"]
    params = fn["parameters"]
    assert len(fn["description"]) > 80                       # the model needs a real description
    assert params["type"] == "object" and params["additionalProperties"] is False
    assert set(params["required"]) <= set(params["properties"])
    for name, spec in params["properties"].items():
        assert spec.get("description"), f"{fn['name']}.{name} has no description"
    json.dumps(schema)                                       # must be serialisable for the API


def test_search_policy_schema_asks_for_english_queries():
    desc = SCHEMAS_BY_NAME["search_policy"]["properties"]["query"]["description"]
    assert "English" in desc and "Kazakh" in desc and "Russian" in desc


def test_city_description_tells_the_model_not_to_translate():
    desc = SCHEMAS_BY_NAME["find_test_sessions"]["properties"]["city"]["description"]
    assert "Нур-Султан" in desc and "Do not translate" in desc


# ------------------------------------------------------------------ validation

def test_valid_arguments_pass():
    args, err = validate_tool_args("calculate_change_fee",
                                   '{"session_id": "ALA-1212-CD", "action": "transfer"}')
    assert err is None and args == {"session_id": "ALA-1212-CD", "action": "transfer"}


def test_null_optional_argument_means_not_given():
    args, err = validate_tool_args("find_test_sessions", '{"city": "Almaty", "module": null}')
    assert err is None and args == {"city": "Almaty"}


@pytest.mark.parametrize("name,raw,expected", [
    ("delete_booking", "{}", "Unknown tool"),
    ("search_policy", "{query: ID}", "not valid JSON"),
    ("search_policy", '["ID documents"]', "must be a JSON object"),
    ("search_policy", '{"query": "ID", "user_id": 7}', "Unexpected argument"),
    ("calculate_change_fee", '{"session_id": "ALA-1212-CD"}', "Missing required"),
    ("search_policy", '{"query": "ID", "top_k": "3"}', "must be an integer"),
    ("search_policy", '{"query": "ID", "top_k": true}', "must be an integer"),
    ("find_test_sessions", '{"city": 42}', "must be a string"),
    ("find_test_sessions", '{"city": "Almaty", "module": "ielts"}', "must be one of"),
    ("calculate_change_fee", '{"session_id": "ALA-1212-CD", "action": "refund"}', "must be one of"),
    ("search_policy", "x" * (MAX_ARGUMENT_CHARS + 1), "longer than"),
])
def test_invalid_arguments_are_refused_before_the_tool_runs(name, raw, expected):
    args, err = validate_tool_args(name, raw)
    assert args is None and expected in err["error"]


def test_test_only_parameters_cannot_be_sent_by_the_model():
    _, err = validate_tool_args("calculate_change_fee",
                                '{"session_id": "ALA-1212-CD", "action": "cancel", "today": "2026-01-01"}')
    assert "Unexpected argument" in err["error"]


# ------------------------------------------------------------------ execution

def test_execute_runs_the_core_function():
    r = execute_tool("calculate_change_fee",
                     '{"session_id": "ala-1212-cd", "action": "transfer", "request_date": "2026-11-20"}')
    assert r["rule_id"] == "TR-2" and r["fee_kzt"] == 60000 and r["days_before_test"] == 22


def test_execute_handles_any_city_spelling():
    r = execute_tool("find_test_sessions", '{"city": "Нур-Султане", "date_from": "2026-12-01", '
                                           '"date_to": "2027-02-28"}')
    assert r["city"] == "Astana"


def test_execute_unknown_city_returns_error_with_available_cities():
    r = execute_tool("find_test_sessions", '{"city": "Тараз"}')
    assert "error" in r and r["available_cities"] == ["Almaty", "Astana", "Shymkent"]


def test_execute_never_raises_even_if_a_tool_crashes(monkeypatch):
    def broken(**_):
        raise ZeroDivisionError("bug")
    monkeypatch.setitem(FUNCTIONS, "estimate_results_date", broken)
    r = execute_tool("estimate_results_date", '{"session_id": "ALA-1212-CD"}')
    assert "failed" in r["error"] and "ZeroDivisionError" in r["error"]


def test_english_policy_query_finds_the_id_section():
    r = execute_tool("search_policy", '{"query": "ID documents test day passport copy", "top_k": 1}')
    assert r["results"][0]["section_id"] == "POL-01"


# ------------------------------------------------------------------ logging

def test_run_tool_call_logs_one_jsonl_line(tmp_path):
    log = tmp_path / "logs" / "tool_calls.jsonl"
    call = ToolCall(id="call_1", name="estimate_results_date", arguments='{"session_id": "AST-1219-PB"}')
    entry = run_tool_call(call, request_id="req1", round_no=1, log_path=log)
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    logged = json.loads(lines[0])
    assert logged["tool"] == "estimate_results_date" and logged["ok"] is True
    assert logged["result"]["results_date"] == "2027-01-01" == entry["result"]["results_date"]
    assert {"time", "request_id", "round", "id", "arguments", "seconds"} <= set(logged)


def test_failed_call_is_logged_as_not_ok(tmp_path):
    log = tmp_path / "calls.jsonl"
    run_tool_call(ToolCall(id="c", name="search_policy", arguments="{bad"), request_id="r",
                  round_no=1, log_path=log)
    assert json.loads(log.read_text(encoding="utf-8"))["ok"] is False


def test_logging_problems_never_stop_the_agent(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("x")
    log_tool_call({"tool": "x"}, blocked / "cannot" / "be" / "created.jsonl")  # no exception
