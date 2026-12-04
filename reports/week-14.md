# Semester Week 14 Progress Report

## Completed Work

- **Multi-round tool loop** (`ielts_agent/agent.py`, `run_agent`). In week 13 the agent had exactly one tool round. Now it works in a loop: in every round the model gets the four tool schemas and the JSON response format and either asks for tools or writes the final answer. After each round the tool results go back with the same `tool_call_id`, and the model decides what to do next. This makes chained questions possible: the model first calls `find_test_sessions` to get a session id and then uses that id in `estimate_results_date` or `calculate_change_fee`. The code never chooses a tool itself.
- **Stopping conditions**:
  - `answered`: the model replies without tool calls; this reply is the final JSON answer (no extra model call).
  - `round_limit`: at most `MAX_TOOL_ROUNDS = 4` tool rounds. The longest chain in my examples needs 2 rounds, so 4 leaves room to correct one wrong call per step.
  - `tool_failures`: if every call failed in `MAX_FAILED_ROUNDS = 2` rounds in a row, the agent stops early. One successful call resets the counter.
  - In both early stops the model gets one last call **without tools** and a message that it cannot call tools any more and must answer from the results it already has. That answer is validated as usual and always gets `needs_human: true`, because the agent did not finish.
- **Repeated calls**: the same tool with the same arguments (ignoring key order and spaces) is not executed a second time. The model gets an error telling it to use the earlier result; the call is logged with `"repeated": true`.
- **Error handling for failed tools and unavailable data** now uses the loop: an invalid argument, an unknown session id or a city without sessions comes back as an error with a hint, and the model can correct its call in the next round or explain what is not available.
- **JSON with tools**: I checked with the real API that `gpt-5.6-luna` accepts `response_format={"type": "json_object"}` together with `tools`. With both, the model either calls a tool or answers in JSON, so the answer round needs no separate model call.
- **System prompt v3**: v2 plus the rules for working in steps, the round limit, "do not repeat a call", and (after the real run, see problems) "always check a session id or a city with a tool".
- **CLI**: the usage line shows the number of tool rounds and the stop reason; `--trace` shows the round of every call.
- **Tests**: 8 new tests (139 in total, all without an API key): chained calls (the id from round 1 is the argument in round 2), the model fixing its arguments after an error, the round limit with the final call without tools, a repeated identical call, early stop after repeated failures, reset of the failure counter, invalid limits, and the prompt rule. Two week 13 tests were updated, because every round now offers the tools again.

AI assistance: Claude Code (Anthropic) wrote the loop, the tests and this report with me and ran the real requests with my API key at my request. I reviewed the code and the results.

## Important Commits

- "Week 14: multi-round tool loop with round limit, repeated-call and failure stops" (`ielts_agent/agent.py`, `ielts_agent/config.py`, `ielts_agent/prompts.py`, `ielts_agent/__main__.py`, `tests/test_agent.py`).
- "Week 14: documentation and progress report" (`PROJECT.md`, `reports/week-14.md`).

The hashes are shown by `git log` and `npm run activity`.

## Current Functionality

Real run of all 11 example requests from the proposal with `gpt-5.6-luna` on 4 December 2026 (`python -m ielts_agent --trace "..."`):

| # | Question | Tools chosen by the model (rounds) | Result | Tokens in / out | Cost | Validation |
|---|---|---|---|---|---|---|
| 1 | Computer Academic tests in Almaty in December? | `find_test_sessions` (1) | ALA-1212-CD, 12 Dec, 4 seats, deadline 7 Dec | 3374 / 184 | $0.000896 | ok |
| 2 | ALA-1212-CD, cost of a transfer today? | `calculate_change_fee` (1) | 8 days left: transfer not possible, medical cases reviewed by staff | 3388 / 224 | $0.000946 | ok |
| 3 | What ID, can I use a photo of my passport? | `search_policy` (1) | original passport or ID card; a photo is not accepted (POL-01) | 3513 / 134 | $0.000863 | ok |
| 4 | Paper test in Astana on 19 December, when are the results? | `find_test_sessions` → `estimate_results_date` (2) | AST-1219-PB, results on 1 January 2027 | 5258 / 227 | $0.001324 | ok |
| 5 | Test in Taraz next month? | none (before the fix), `find_test_sessions` (after) | no sessions in Taraz; Almaty, Astana, Shymkent have sessions | 3366 / 96 | $0.000788 | ok |
| 6 | Polite email about special arrangements | none | a short email | 1602 / 114 | $0.000457 | ok |
| 7 | Band score after two weeks? | none | cannot predict scores | 1593 / 82 | $0.000417 | ok |
| 8 | Алматыда желтоқсанда компьютерлік Academic тест бар ма? | `find_test_sessions` (1), city "Алматы" | same as 1, answer in Kazakh | 3373 / 195 | $0.000909 | ok |
| 9 | Я записан на ALA-1212-CD. Сколько будет стоить перенос сегодня? | `calculate_change_fee` (1) | same as 2, answer in Russian | 3370 / 198 | $0.000912 | ok |
| 10 | Тест күні қандай құжат алып келу керек? | `search_policy` (1), English query | POL-01, answer in Kazakh | 3511 / 157 | $0.000891 | ok |
| 11 | Есть ли paper test в Нур-Султане в декабре? | `find_test_sessions` (1), city "Нур-Султан" → Astana | AST-1219-PB, 19 Dec, 7 seats, answer in Russian | 3372 / 197 | $0.000911 | ok |

Two extra questions:

| Question | Tools (rounds) | Result | Cost | Validation |
|---|---|---|---|---|
| Find the paper test in Shymkent in December and tell me how much I get back if I cancel it today. | `find_test_sessions` → `calculate_change_fee` (2) | SHY-1212-PB, 8 days left, rule CA-3: refund 0 KZT | $0.001464 | ok |
| Сколько стоит перенос сессии ALA-9999-CD? | `calculate_change_fee` (1, after the fix) | "session not found", answer in Russian | $0.000787 | ok |

The chained question (example 4), which failed in week 13 with `needs_human: true`, now works:

```text
-> round 1: find_test_sessions({"city":"Astana","delivery":"paper","date_from":"2026-12-19","date_to":"2026-12-19"})
   {"city": "Astana", "count": 1, "sessions": [{"session_id": "AST-1219-PB", "date": "2026-12-19", ...}]}
-> round 2: estimate_results_date({"session_id":"AST-1219-PB"})
   {"session_id": "AST-1219-PB", "results_date": "2027-01-01", "rule_id": "RE-PB", "policy_section": "POL-09"}

For the paper IELTS test in Astana on 19 December 2026, your results will be available online on 1 January 2027.
[gpt-5.6-luna | tools: find_test_sessions, estimate_results_date | 2 tool rounds, stop: answered | 3 model calls | 5258 in / 227 out tokens | 7.36s | $0.001324 | validation: ok]
```

Summary of the run: 13 of 13 answers passed validation and were in the language of the question. The model chose tools by itself, passed the cities exactly as written ("Алматы", "Нур-Султан"), turned "in December" and "next month" into the right date ranges and "today" into today's date, and wrote English policy queries for Kazakh questions. No real question reached the round limit or the failure limit; these stops are covered by the tests.

Tests: `python -m pytest -q` gives 139 passed; `npm test` passes.

## Problems Encountered

1. **Answers without checking.** For "Сколько стоит перенос сессии ALA-9999-CD?" the model answered "the id was not found among the available data" **without calling any tool**. The statement happened to be true, but it was not checked. The validation accepted it, because the answer had no facts. The Taraz question was answered the same way (from the city list in the prompt).
2. **The validation does not read the answer text.** Only `facts` and `sources` are compared with the tool results. Problem 1 shows that a wrong statement without facts would also pass.
3. **Endless loops.** A model can keep asking for tools, or repeat the same failing call.
4. **What to answer when the agent stops early.** Without tools the model would have nothing to say, and returning only "error" is not useful for the user.
5. **Higher cost.** Every round now sends the four tool schemas (823 tokens) again. A one-tool question costs about 3370 input tokens instead of about 2380 in week 13 ($0.0009 instead of $0.0007); a two-round chain costs about $0.0013–0.0015.
6. **Dates in the answer text.** Some Kazakh and Russian answers write dates in ISO form ("2026-12-12 күні") instead of "12 желтоқсан". Answer 11 also keeps the English words "paper test" from the question.

## Solutions

1. Prompt v3 now says: always check a session id or a city the user mentions with a tool, and never say from memory that it does not exist. After this change both questions were run again: the model called `calculate_change_fee` for ALA-9999-CD and `find_test_sessions` for Taraz, and the general question (Academic versus General Training) still used no tool. A test checks that the rule is in the prompt.
2. Not solved yet. It is the main item for week 15: check the answer text for numbers and dates that are not in the facts, and treat "not found" claims without a tool call as ungrounded.
3. Three limits in code, not only in the prompt: at most 4 tool rounds, no second execution of an identical call, and an early stop after 2 rounds in a row where every call failed.
4. After an early stop the model gets one last call without tools and a clear message to answer only from the results it already has. The answer is validated and gets `needs_human: true`.
5. Accepted: about $0.001 per question is still very small, and offering the tools in every round is what makes chaining possible. I will compare the cost per question type in the week 16 evaluation.
6. Recorded for week 16, when I evaluate the answer language more carefully.

## What I Learned

- An agent loop needs stopping conditions in code. The prompt can ask the model not to repeat calls, but only the round counter, the repeated-call check and the failure counter guarantee that a request ends.
- Chaining comes from the conversation history: the tool message from round 1 is in the messages of round 2, so the model can read the session id and use it as an argument. My code does not pass the id itself.
- `response_format` JSON and `tools` can be used together: the model then answers either with tool calls or with a JSON object, which saves one model call per question.
- A validator that only checks structured facts can be fooled by a confident sentence with no facts. Real runs found this; the scripted tests could not, because the fake model does what I write.

## Next Week

- Check the answer text against the tool results (numbers and dates that appear in the text must be in `facts`), and handle "not found" claims made without a tool call.
- Retry once when the final answer is not valid JSON or fails validation, before using the fallback.
- Failure tests with a mocked client in the loop: timeout or 5xx in the middle of a chain, a tool that raises in round 2.
- Expand the test suite and update the documentation.
