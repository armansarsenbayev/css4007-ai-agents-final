# Semester Week 13 Progress Report

## Completed Work

- **Four LLM tools with JSON schemas** (`ielts_agent/tools.py`): `find_test_sessions`, `calculate_change_fee`, `search_policy` and `estimate_results_date`, in the OpenAI function calling format. Every parameter has its own description that says when to send it and when to leave it out (the lesson from HW4, where one ambiguous sentence in a parameter description changed the accuracy from 15/20 to 19/20). Enums are used for `module`, `delivery` and `action`. The `query` of `search_policy` must be written in English, whatever the user's language, because the handbook is in English. The `city` must be passed exactly as the user wrote it: `normalize_city` handles the spellings, so the model does not translate or correct city names.
- **Argument validation before every tool call** (`validate_tool_args`): known tool name, `arguments` is valid JSON and a JSON object, no extra keys, required keys present, correct types (a boolean is not accepted as an integer), enum values, and a size limit of 2000 characters. An explicit `null` is treated as "not given". The test-only parameters `data` and `today` cannot be sent by the model, because extra keys are refused.
- **Safe execution** (`execute_tool`): validates, then runs the core function. It never raises: an invalid call or even a crash inside a tool becomes `{"error": ..., "hint": ...}`, which goes back to the model as the tool result.
- **Tool call log** (`log_tool_call`, `run_tool_call`): one JSON line per call in `logs/tool_calls.jsonl` with time, request id, round, call id, tool name, raw arguments, ok flag, result and duration. `logs/` is in `.gitignore`. A logging problem never stops the agent. The API key is never logged.
- **The agent** (`ielts_agent/agent.py`, `run_agent`): the model gets the question and the four tool schemas and decides itself whether it needs tools and which ones. If it asks for tools, every call (also several in parallel) is validated, executed and logged, and each result is sent back as a `tool` message with the same `tool_call_id`. Then the model writes the final JSON answer (requested with `response_format` JSON), which is checked by the week 12 validator: fields, language, `tools_used`, and the grounding of every fact and source in the tool results. If the model needs no tool (greeting, general explanation, help with an email), its first reply is the final answer.
- **System prompt v2**: today's date is inserted into the prompt (needed for "today" and for month names), plus rules for choosing tools, for reading tool errors (for example, list the cities that do have sessions) and for English policy queries.
- **CLI**: `python -m ielts_agent "question"` now uses the agent; `--trace` prints every tool call and its result; `--no-tools` keeps the week 12 mode without tools for comparison. The usage line shows the tools used, the number of model calls, tokens, time, cost and the validation result.
- **Tests**: 39 new pytest tests (130 in total, all without an API key). `tests/test_tools.py`: schema shape and descriptions, 11 kinds of invalid arguments, execution with different city spellings, a crashing tool, logging. `tests/test_agent.py`: a scripted fake model that selects tools, so the whole flow is tested: tool selection, the same id for the result, parallel calls, a tool error that reaches the model, invalid arguments, an unknown tool (`book_test`), an invented fee caught by the grounding check, a question without tools, and the CLI.

AI assistance: I used Claude Code (Anthropic) to write the tool layer, the agent and the tests together with me. I ran the tests and the tool calls and checked the results.

## Important Commits

- "Week 13: tool schemas, argument validation, safe execution and tool call log" (`ielts_agent/tools.py`, `tests/test_tools.py`).
- "Week 13: agent with model tool selection, prompt v2 and CLI trace" (`ielts_agent/agent.py`, `ielts_agent/prompts.py`, `ielts_agent/__main__.py`, `tests/test_agent.py`).
- "Week 13: documentation and progress report" (`PROJECT.md`, `reports/week-13.md`).

The hashes are shown by `git log` and `npm run activity`.

## Current Functionality

The model can now call the four tools. The tool layer runs on the mock data; these are real outputs of `execute_tool` with arguments as the model sends them:

```text
find_test_sessions {"city": "Алматыда", "module": "academic", "date_from": "2026-12-01", "date_to": "2026-12-31"}
→ city "Almaty", 2 sessions: ALA-1205-PB (12 seats, registration_closed), ALA-1212-CD (4 seats, open)

search_policy {"query": "ID documents test day passport copy", "top_k": 1}
→ POL-01 "Identification documents", score 6.952

calculate_change_fee {"session_id": "ALA-1212-CD", "action": "refund"}
→ {"error": "Argument 'action' must be one of: transfer, cancel."}

find_test_sessions {"city": "Тараз"}
→ {"error": "There are no test sessions in 'Тараз'.", "hint": "Tell the user which cities have sessions. Do not guess another city.",
   "available_cities": ["Almaty", "Astana", "Shymkent"], "similar_cities": []}

book_test {}
→ {"error": "Unknown tool 'book_test'.", "available_tools": ["calculate_change_fee", "estimate_results_date", "find_test_sessions", "search_policy"]}
```

The full flow (model chooses a tool, the tool runs, the result goes back with the same id, the final answer is validated) is covered by the scripted-model tests. For example, when the fake model writes "The transfer costs 45000 KZT" after the tool returned 60000, the grounding check rejects the answer and the user gets the fallback with `needs_human: true`.

Real run with `gpt-5.6-luna` and my API key:

```bash
python -m ielts_agent --trace "Are there computer-delivered Academic tests in Almaty in December?"
python -m ielts_agent --trace "Я записан на ALA-1212-CD. Сколько будет стоить перенос, если сделать его сегодня?"
python -m ielts_agent --trace "Тест күні қандай құжат алып келу керек?"
python -m ielts_agent --trace "Есть ли тест в Таразе?"
python -m ielts_agent --trace "What is the difference between IELTS Academic and General Training?"
```

The output of these runs (tools chosen, tokens, cost, validation) is added to this report after the run.

Tests: `python -m pytest -q` gives 130 passed; `npm test` passes.

## Problems Encountered

1. **Test-only parameters.** The core functions have optional `data` and `today` parameters for tests. If the model sent `"today": "2026-01-01"`, it could change the fee window.
2. **`null` values.** Models sometimes send optional arguments as `null` instead of leaving them out.
3. **A crash inside a tool** would have ended the whole request with a Python exception.
4. **Dates.** For "today" and "in December" the model needs to know the current date, which it does not have.
5. **Chained questions.** "When will I get my results if I take the paper test in Astana on 19 December?" needs two steps: first `find_test_sessions` for the session id, then `estimate_results_date`. With one tool round the model can only call tools whose arguments it already knows.
6. **Measuring the cost of the tool definitions.** I wanted to count the tokens of the four schemas with tiktoken, but the tokenizer file could not be downloaded in my environment.

## Solutions

1. The schemas have `additionalProperties: false`, and `validate_tool_args` refuses any key that is not in the schema, so `data` and `today` can never come from the model. A test checks this.
2. An explicit `null` is removed and treated as "not given"; a `null` for a required argument is reported as missing.
3. `execute_tool` catches every exception and returns an error with a hint for the model; the failed call is logged with `ok: false`.
4. Prompt v2 contains "Today is YYYY-MM-DD" and the rule for the year of a named month.
5. Not solved yet, on purpose: the multi-round loop with a round limit is the plan for week 14. For now the agent offers parallel calls in one round, and the prompt tells the model to call `find_test_sessions` first when it does not know a session id.
6. I will measure it from the API instead: the same question with and without tools, comparing `usage.prompt_tokens`, in the real run.

## What I Learned

- The model never runs a function itself. It only returns a name and an `arguments` string, and my code decides whether and how it runs. Validation has to happen before the call, because the string can be invalid JSON, have extra keys or values outside the enum.
- Every `tool_call_id` needs exactly one `tool` message with the same id, also when the call failed. The assistant message with the `tool_calls` must stay in the history before the results.
- Errors as data with a hint (for example the list of available cities) let the model explain the situation to the user instead of guessing.
- A scripted fake model is enough to test the whole agent flow without an API key and without paying for requests.

## Next Week

- Turn the one-round flow into a loop: the model can call tools again after seeing the results (chained tools), with a round limit (`MAX_TOOL_ROUNDS`) and a fallback when the limit is reached.
- Handle repeated failing tool calls and unavailable data in the loop.
- Real runs of the 11 example requests from the proposal with `gpt-5.6-luna`, including the chained example and the Kazakh, Russian and English versions.
- Measure the token cost of the tool definitions from `usage.prompt_tokens`.
