"""The agent with a scripted fake model: tool selection, execution, final answer. No API key."""
import json
from datetime import date
from types import SimpleNamespace

from ielts_agent import config
from ielts_agent.__main__ import main
from ielts_agent.agent import run_agent

SETTINGS = config.Settings(api_key="test-key", model="gpt-5.6-luna", base_url=None,
                           reasoning_effort="none")
TODAY = date(2026, 11, 20)


def response(content=None, tool_calls=(), prompt_tokens=100, completion_tokens=20):
    calls = [SimpleNamespace(id=f"call_{i}", type="function",
                             function=SimpleNamespace(name=n, arguments=a))
             for i, (n, a) in enumerate(tool_calls)]
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls or None))],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens))


class ScriptedClient:
    """Returns the scripted responses in order and records every request."""

    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=str)))
        return self.responses.pop(0)


def answer_json(**fields):
    base = {"language": "en", "answer": "ok", "facts": [], "sources": [], "tools_used": [],
            "needs_human": False}
    return json.dumps(base | fields, ensure_ascii=False)


def run(question, client, tmp_path):
    return run_agent(question, client=client, settings=SETTINGS, today=TODAY,
                     log_path=tmp_path / "tool_calls.jsonl")


def test_model_selects_tool_and_answer_is_grounded(tmp_path):
    client = ScriptedClient(
        response(tool_calls=[("calculate_change_fee",
                              '{"session_id": "ALA-1212-CD", "action": "transfer", "request_date": "2026-11-20"}')]),
        response(answer_json(language="ru", answer="Перенос стоит 60000 тенге (правило TR-2).",
                             facts=[{"label": "transfer fee", "value": 60000},
                                    {"label": "days before test", "value": 22}],
                             sources=["TR-2"], tools_used=["calculate_change_fee"])),
    )
    res = run("Сколько стоит перенос ALA-1212-CD?", client, tmp_path)
    assert res.errors == [] and res.answer["facts"][0]["value"] == 60000
    assert res.tools_called == ["calculate_change_fee"] and res.model_calls == 2
    assert res.input_tokens == 200 and res.output_tokens == 40 and res.cost_usd > 0


def test_first_request_offers_all_four_tools_and_today(tmp_path):
    client = ScriptedClient(response(answer_json(answer="Hello! How can I help?")))
    run("Hello", client, tmp_path)
    first = client.requests[0]
    assert sorted(t["function"]["name"] for t in first["tools"]) == [
        "calculate_change_fee", "estimate_results_date", "find_test_sessions", "search_policy"]
    assert "Today is 2026-11-20" in first["messages"][0]["content"]
    assert "temperature" not in first and first["reasoning_effort"] == "none"


def test_tool_result_goes_back_with_the_same_id(tmp_path):
    client = ScriptedClient(
        response(tool_calls=[("estimate_results_date", '{"session_id": "AST-1219-PB"}')]),
        response(answer_json(answer="Results on 2027-01-01.", facts=[{"label": "results", "value": "2027-01-01"}],
                             tools_used=["estimate_results_date"])),
    )
    run("When are results for AST-1219-PB?", client, tmp_path)
    second = client.requests[1]["messages"]
    assistant, tool_msg = second[2], second[3]
    assert assistant["tool_calls"][0]["id"] == "call_0" == tool_msg["tool_call_id"]
    assert json.loads(tool_msg["content"])["results_date"] == "2027-01-01"
    # week 14: every round offers the tools again, so the model may continue with another tool
    assert len(client.requests[1]["tools"]) == 4
    assert client.requests[1]["response_format"] == {"type": "json_object"}


def test_no_tool_for_a_general_question(tmp_path):
    client = ScriptedClient(response(answer_json(answer="Academic is for university, General Training for work.")))
    res = run("What is the difference between Academic and General Training?", client, tmp_path)
    assert res.errors == [] and res.trace == [] and res.model_calls == 1
    assert not (tmp_path / "tool_calls.jsonl").exists()


def test_parallel_tool_calls_are_all_executed_and_logged(tmp_path):
    client = ScriptedClient(
        response(tool_calls=[("search_policy", '{"query": "ID documents passport"}'),
                             ("find_test_sessions", '{"city": "Shymkent", "date_from": "2026-12-01", "date_to": "2026-12-31"}')]),
        response(answer_json(answer="Bring your passport. Shymkent has SHY-1212-PB.",
                             sources=["POL-01", "SHY-1212-PB"], tools_used=["search_policy", "find_test_sessions"])),
    )
    res = run("What ID do I need, and is there a test in Shymkent in December?", client, tmp_path)
    assert res.errors == [] and res.tools_called == ["search_policy", "find_test_sessions"]
    assert len((tmp_path / "tool_calls.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    assert [m["role"] for m in client.requests[1]["messages"]][-2:] == ["tool", "tool"]


def test_tool_error_reaches_the_model_and_is_not_a_crash(tmp_path):
    client = ScriptedClient(
        response(tool_calls=[("find_test_sessions", '{"city": "Тараз"}')]),
        response(answer_json(language="ru", answer="В Таразе тестов нет. Есть Almaty, Astana и Shymkent.",
                             needs_human=False, tools_used=["find_test_sessions"])),
    )
    res = run("Есть ли тест в Таразе?", client, tmp_path)
    assert res.errors == [] and res.trace[0]["ok"] is False
    assert "available_cities" in json.loads(client.requests[1]["messages"][-1]["content"])


def test_invalid_arguments_from_the_model_become_a_tool_error(tmp_path):
    client = ScriptedClient(
        response(tool_calls=[("calculate_change_fee", '{"session_id": "ALA-1212-CD", "action": "refund"}')]),
        response(answer_json(answer="Sorry, I could not calculate it.", needs_human=True)),
    )
    res = run("How much do I get back for ALA-1212-CD?", client, tmp_path)
    assert "must be one of" in res.trace[0]["result"]["error"]


def test_invented_fee_is_caught_by_the_grounding_check(tmp_path):
    client = ScriptedClient(
        response(tool_calls=[("calculate_change_fee",
                              '{"session_id": "ALA-1212-CD", "action": "transfer", "request_date": "2026-11-20"}')]),
        response(answer_json(answer="The transfer costs 45000 KZT.", facts=[{"label": "fee", "value": 45000}],
                             tools_used=["calculate_change_fee"])),
    )
    res = run("How much is a transfer of ALA-1212-CD?", client, tmp_path)
    assert res.answer["needs_human"] is True and any("45000" in e for e in res.errors)


def test_unknown_tool_requested_by_the_model(tmp_path):
    client = ScriptedClient(
        response(tool_calls=[("book_test", '{"session_id": "ALA-1212-CD"}')]),
        response(answer_json(answer="I cannot book tests.", needs_human=True)),
    )
    res = run("Book me on ALA-1212-CD", client, tmp_path)
    assert "Unknown tool" in res.trace[0]["result"]["error"]


def test_cli_uses_the_agent_and_prints_tools(monkeypatch, capsys, tmp_path):
    import ielts_agent.__main__ as cli
    import ielts_agent.tools as tools
    from ielts_agent.model_client import complete

    client = ScriptedClient(
        response(tool_calls=[("estimate_results_date", '{"session_id": "ALA-1212-CD"}')]),
        response(answer_json(answer="Results on 2026-12-15.", facts=[{"label": "results", "value": "2026-12-15"}],
                             tools_used=["estimate_results_date"])),
    )

    def fake_complete(messages, client=None, settings=None, **kwargs):
        return complete(messages, client=fake_client, settings=SETTINGS, **kwargs)

    fake_client = client
    monkeypatch.setattr(tools, "LOG_PATH", tmp_path / "tool_calls.jsonl")
    monkeypatch.setattr(cli, "complete", fake_complete)
    assert main(["--trace", "When are the results of ALA-1212-CD?"]) == 0
    out = capsys.readouterr().out
    assert "-> round 1: estimate_results_date" in out and "stop: answered" in out and "tools: estimate_results_date" in out and "validation: ok" in out


# ---------------------------------------------------------------- week 14: the multi-round loop

def test_chained_tools_session_id_then_results_date(tmp_path):
    """The model uses the session id from round 1 as the argument of round 2."""
    client = ScriptedClient(
        response(tool_calls=[("find_test_sessions",
                              '{"city": "Astana", "delivery": "paper", "date_from": "2026-12-19", "date_to": "2026-12-19"}')]),
        response(tool_calls=[("estimate_results_date", '{"session_id": "AST-1219-PB"}')]),
        response(answer_json(answer="Results on 2027-01-01.", facts=[{"label": "results", "value": "2027-01-01"}],
                             sources=["AST-1219-PB", "RE-PB"], tools_used=["find_test_sessions", "estimate_results_date"])),
    )
    res = run("Paper test in Astana on 19 December: when are the results?", client, tmp_path)
    assert res.errors == [] and res.stop_reason == "answered"
    assert res.tools_called == ["find_test_sessions", "estimate_results_date"]
    assert [t["round"] for t in res.trace] == [1, 2] and res.rounds == 2 and res.model_calls == 3
    # round 2 request contains the result of round 1, so the model could read the id from it
    round2_messages = client.requests[1]["messages"]
    assert "AST-1219-PB" in round2_messages[-1]["content"] and round2_messages[-1]["role"] == "tool"


def test_model_fixes_its_arguments_after_a_tool_error(tmp_path):
    client = ScriptedClient(
        response(tool_calls=[("calculate_change_fee", '{"session_id": "ALA-1212-CD", "action": "refund"}')]),
        response(tool_calls=[("calculate_change_fee",
                              '{"session_id": "ALA-1212-CD", "action": "cancel", "request_date": "2026-11-20"}')]),
        response(answer_json(answer="You get 32000 KZT back.", facts=[{"label": "refund", "value": 32000}],
                             tools_used=["calculate_change_fee"])),
    )
    res = run("How much do I get back if I cancel ALA-1212-CD?", client, tmp_path)
    assert [t["ok"] for t in res.trace] == [False, True]
    assert res.errors == [] and res.answer["facts"][0]["value"] == 32000 and res.stop_reason == "answered"


def test_round_limit_stops_the_loop_and_asks_for_a_final_answer(tmp_path):
    looping = [response(tool_calls=[("search_policy", f'{{"query": "late arrival {i}"}}')]) for i in range(3)]
    client = ScriptedClient(*looping, response(answer_json(answer="Arrive 30 minutes early.", sources=["POL-03"],
                                                           tools_used=["search_policy"])))
    res = run_agent("Late arrival?", client=client, settings=SETTINGS, today=TODAY,
                    log_path=tmp_path / "log.jsonl", max_rounds=3)
    assert res.rounds == 3 and res.stop_reason == "round_limit" and res.model_calls == 4
    last = client.requests[-1]
    assert "tools" not in last and "round limit" in last["messages"][-1]["content"]
    assert res.errors == [] and res.answer["needs_human"] is True   # stopped early -> a human checks


def test_repeated_identical_call_is_not_executed_again(tmp_path):
    same = '{"city": "Almaty", "module": "academic"}'
    client = ScriptedClient(
        response(tool_calls=[("find_test_sessions", same)]),
        response(tool_calls=[("find_test_sessions", '{"module": "academic",  "city": "Almaty"}')]),  # same, other order
        response(answer_json(answer="See the sessions above.", tools_used=["find_test_sessions"])),
    )
    res = run("Academic tests in Almaty?", client, tmp_path)
    assert [t.get("repeated", False) for t in res.trace] == [False, True]
    assert "already called" in res.trace[1]["result"]["error"]
    log = (tmp_path / "tool_calls.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(log) == 2 and json.loads(log[1])["repeated"] is True


def test_repeated_failures_stop_early_with_needs_human(tmp_path):
    client = ScriptedClient(
        response(tool_calls=[("book_test", "{}")]),
        response(tool_calls=[("calculate_change_fee", '{"session_id": "XXX", "action": "transfer"}')]),
        response(answer_json(answer="I cannot do this.", needs_human=False)),
    )
    res = run("Book and move my test", client, tmp_path)
    assert res.stop_reason == "tool_failures" and res.rounds == 2 and res.model_calls == 3
    assert "keep failing" in client.requests[-1]["messages"][-1]["content"]
    assert res.answer["needs_human"] is True


def test_one_successful_call_resets_the_failure_counter(tmp_path):
    client = ScriptedClient(
        response(tool_calls=[("find_test_sessions", '{"city": "Taraz"}')]),             # fails
        response(tool_calls=[("find_test_sessions", '{"city": "Shymkent"}')]),          # works
        response(tool_calls=[("estimate_results_date", '{"session_id": "SHY-9999-PB"}')]),  # fails
        response(answer_json(answer="Shymkent has sessions.", tools_used=["find_test_sessions"])),
    )
    res = run("Taraz or Shymkent?", client, tmp_path)
    assert res.stop_reason == "answered" and res.rounds == 3


def test_invalid_limits_are_refused():
    import pytest
    with pytest.raises(ValueError):
        run_agent("x", client=ScriptedClient(), settings=SETTINGS, max_rounds=0)


def test_prompt_v3_requires_checking_ids_and_cities_with_a_tool():
    # Real run, week 14: for "ALA-9999-CD" the model said "not found" without calling any tool.
    from ielts_agent.prompts import system_prompt_v3
    prompt = system_prompt_v3(TODAY, max_rounds=4)
    assert "at most 4 tool rounds" in prompt
    assert "never say from memory that a session or a city does not exist" in prompt
