# Semester Week 13 Progress Report

## Completed Work

- **Four LLM tools with JSON schemas** (`ielts_agent/tools.py`): `find_test_sessions`, `calculate_change_fee`, `search_policy` and `estimate_results_date`, in the OpenAI function calling format. Every parameter has its own description that says when to send it and when to leave it out (the lesson from HW4, where one ambiguous sentence in a parameter description changed the accuracy from 15/20 to 19/20). Enums are used for `module`, `delivery` and `action`. The `query` of `search_policy` must be written in English, whatever the user's language, because the handbook is in English. The `city` must be passed exactly as the user wrote it: `normalize_city` handles the spellings, so the model does not translate or correct city names.
- **Argument validation before every tool call** (`validate_tool_args`): known tool name, `arguments` is valid JSON and a JSON object, no extra keys, required keys present, correct types (a boolean is not accepted as an integer), enum values, and a size limit of 2000 characters. An explicit `null` is treated as "not given". The test-only parameters `data` and `today` cannot be sent by the model, because extra keys are refused.
- **Safe execution** (`execute_tool`): validates, then runs the core function. It never raises: an invalid call or even a crash inside a tool becomes `{"error": ..., "hint": ...}`, which goes back to the model as the tool result.
- **Tool call log** (`log_tool_call`, `run_tool_call`): one JSON line per call in `logs/tool_calls.jsonl` with time, request id, round, call id, tool name, raw arguments, ok flag, result and duration. `logs/` is in `.gitignore`. A logging problem never stops the agent. The API key is never logged.
- **The agent** (`ielts_agent/agent.py`, `run_agent`): the model gets the question and the four tool schemas and decides itself whether it needs tools and which ones. If it asks for tools, every call (also several in parallel) is validated, executed and logged, and each result is sent back as a `tool` message with the same `tool_call_id`. Then the model writes the final JSON answer (requested with `response_format` JSON), which is checked by the week 12 validator: fields, language, `tools_used`, and the grounding of every fact and source in the tool results. If the model needs no tool (greeting, general explanation, help with an email), its first reply is the final answer.
- **System prompt v2**: today's date is inserted into the prompt (needed for "today" and for month names), plus rules for choosing tools, for reading tool errors (for example, list the cities that do have sessions) and for English policy queries.
- **CLI**: `python -m ielts_agent "question"` now uses the agent; `--trace` prints every tool call and its result; `--no-tools` keeps the week 12 mode without tools for comparison. The usage line shows the tools used, the number of model calls, tokens, time, cost and the validation result.
- **Tests**: 40 new pytest tests (131 in total, all without an API key). `tests/test_tools.py`: schema shape and descriptions, 11 kinds of invalid arguments, execution with different city spellings, a crashing tool, logging. `tests/test_agent.py`: a scripted fake model that selects tools, so the whole flow is tested: tool selection, the same id for the result, parallel calls, a tool error that reaches the model, invalid arguments, an unknown tool (`book_test`), an invented fee caught by the grounding check, a question without tools, and the CLI.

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

Real run with `gpt-5.6-luna` (29 November 2026, `python -m ielts_agent --trace --json "..."`):

| Question | Tool chosen by the model (arguments) | Result | Model calls | Tokens in / out | Cost | Validation |
|---|---|---|---|---|---|---|
| Are there computer-delivered Academic tests in Almaty in December? | `find_test_sessions` (city "Almaty", academic, computer, 2026-12-01 … 2026-12-31) | ALA-1212-CD on 12 December, 4 seats, deadline 7 December | 2 | 2377 / 216 | $0.000735 | ok |
| Я записан на ALA-1212-CD. Сколько будет стоить перенос, если сделать его сегодня? | `calculate_change_fee` (ALA-1212-CD, transfer, 2026-11-29) | 13 days left, rule TR-3: transfer not possible, medical exception POL-08, answer in Russian | 2 | 2383 / 197 | $0.000713 | ok (after the fix, see problem 7) |
| Тест күні қандай құжат алып келу керек? | `search_policy` (query in English: "test day required ID documents what to bring") | POL-01 and POL-02, answer in Kazakh | 2 | 2514 / 196 | $0.000738 | ok |
| Есть ли тест в Таразе? | none | "sessions only in Almaty, Astana and Shymkent", in Russian | 1 | 1501 / 55 | $0.000366 | ok |
| What is the difference between IELTS Academic and General Training? | none (correct: general question) | general explanation | 1 | 1504 / 110 | $0.000433 | ok |
| If I take the paper test in Astana on 19 December, when will I get my results? | `find_test_sessions` (Astana, paper, December) | found AST-1219-PB, but could not call `estimate_results_date` in the same round; `needs_human: true` | 2 | 2384 / 157 | $0.000665 | ok |

Example trace and final answer (Russian question, after the fix):

```text
-> calculate_change_fee({"session_id":"ALA-1212-CD","action":"transfer","request_date":"2026-11-29"})
   {"session_id": "ALA-1212-CD", "days_before_test": 13, "rule_id": "TR-3", "allowed": false, "fee_kzt": null,
    "policy_section": "POL-06", "exception_policy_section": "POL-08", "note": "Transfer is not possible ..."}

{"language": "ru",
 "answer": "Перенос на сегодня невозможен: до теста осталось 13 дней. Медицинские случаи рассматриваются сотрудниками центра индивидуально; обратитесь в центр для проверки исключения.",
 "facts": [{"label": "Days before test", "value": 13}, {"label": "Rule ID", "value": "TR-3"}, ...],
 "sources": ["ALA-1212-CD", "TR-3", "POL-06", "POL-08"], "tools_used": ["calculate_change_fee"], "needs_human": true}
```

What the run shows:

- In 4 of 6 questions the model chose the right tool with correct arguments by itself: it turned "in December" into the right date range, used today's date from the prompt for "сегодня", and wrote the policy query in English for a Kazakh question. For the general question it correctly called no tool.
- All six answers are in the language of the question, and no answer contains an invented date or amount.
- Every tool call is written to `logs/tool_calls.jsonl` (checked: the log contains no API key).
- Cost of the tool definitions, measured from `usage.prompt_tokens` (same prompt v2 and question, with and without `tools`): 672 vs 1495 input tokens, so the four schemas cost **823 tokens** per model call. A question with one tool costs about $0.0007, about 3.5 times more than the week 12 answer without tools.

Tests: `python -m pytest -q` gives 131 passed; `npm test` passes.

## Problems Encountered

1. **Test-only parameters.** The core functions have optional `data` and `today` parameters for tests. If the model sent `"today": "2026-01-01"`, it could change the fee window.
2. **`null` values.** Models sometimes send optional arguments as `null` instead of leaving them out.
3. **A crash inside a tool** would have ended the whole request with a Python exception.
4. **Dates.** For "today" and "in December" the model needs to know the current date, which it does not have.
5. **Chained questions.** "When will I get my results if I take the paper test in Astana on 19 December?" needs two steps: first `find_test_sessions` for the session id, then `estimate_results_date`. With one tool round the model can only call tools whose arguments it already knows.
6. **Measuring the cost of the tool definitions.** I wanted to count the tokens of the four schemas with tiktoken, but the tokenizer file could not be downloaded in my environment.
7. **A correct answer was rejected in the real run.** For the Russian transfer question (13 days before the test) the model correctly said that a transfer is not possible and cited POL-08, the section about medical cases. The grounding check rejected the answer ("source not found in tool results: 'POL-08'") and the user got the fallback. The id was only inside the free-text `note` of the tool result, and the check only compares whole values, not words inside sentences.
8. **The Taraz question was answered without a tool.** The system prompt names the three cities, so the model answered from the prompt instead of calling `find_test_sessions`. The answer was correct, but it did not use the tool's `available_cities` list.
9. **Chained question in the real run.** As expected from problem 5, the model found AST-1219-PB but could not ask for the results date in the same round, so it answered with `needs_human: true` instead of the date.

## Solutions

1. The schemas have `additionalProperties: false`, and `validate_tool_args` refuses any key that is not in the schema, so `data` and `today` can never come from the model. A test checks this.
2. An explicit `null` is removed and treated as "not given"; a `null` for a required argument is reported as missing.
3. `execute_tool` catches every exception and returns an error with a hint for the model; the failed call is logged with `ok: false`.
4. Prompt v2 contains "Today is YYYY-MM-DD" and the rule for the year of a named month.
5. Not solved yet, on purpose: the multi-round loop with a round limit is the plan for week 14. For now the agent offers parallel calls in one round, and the prompt tells the model to call `find_test_sessions` first when it does not know a session id.
6. I measured it from the API instead: the same prompt and question with and without `tools` gives 672 and 1495 input tokens, so the four schemas cost 823 tokens per model call.
7. I did not make the check weaker (searching inside free text would also accept ids from any sentence). Instead the tool now returns the id as a separate field, `exception_policy_section: "POL-08"`, next to the note. A regression test reproduces the real case, and the same question passed validation in the second run. Lesson: everything the model may cite has to be a separate value in the tool result.
8. Accepted for now: the answer is grounded in the system prompt, which is fixed and written by me. If the list of cities ever changes, the prompt must not repeat it; I will check this case again in the week 16 evaluation.
9. This is the main task for week 14: the multi-round loop.

## What I Learned

- The model never runs a function itself. It only returns a name and an `arguments` string, and my code decides whether and how it runs. Validation has to happen before the call, because the string can be invalid JSON, have extra keys or values outside the enum.
- Every `tool_call_id` needs exactly one `tool` message with the same id, also when the call failed. The assistant message with the `tool_calls` must stay in the history before the results.
- Errors as data with a hint (for example the list of available cities) let the model explain the situation to the user instead of guessing.
- A scripted fake model is enough to test the whole agent flow without an API key and without paying for requests.

## Next Week

- Turn the one-round flow into a loop: the model can call tools again after seeing the results (chained tools), with a round limit (`MAX_TOOL_ROUNDS`) and a fallback when the limit is reached.
- Handle repeated failing tool calls and unavailable data in the loop.
- Real runs of the 11 example requests from the proposal with `gpt-5.6-luna`, including the chained example and the Kazakh, Russian and English versions.
- Run the chained example again with the loop: `find_test_sessions` → `estimate_results_date` must give 2027-01-01.
