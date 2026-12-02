# CLAUDE.md

Guidance for Claude Code when working in this repo. Read `README.md` for the full picture; this file is the short, practical version.

## What this is
A guardrailed, token-efficient chatbot for **students on Grovator** (Grok Learning's ed-tech platform). It answers questions about Grovator's sensors, kits, wiring, block code and the platform, remembers the conversation, refuses anything off-topic, and shows tokens used vs. a naive bot. Students only: there are no teacher/admin roles, student-data tools or long-term memory (removed 1 Dec 2026; do not re-add without asking).

- `backend/` FastAPI + RAG (Qdrant, fastembed, Redis) + Anthropic Claude Haiku 5.5 (the only LLM; the Groq / Gemini test clients were removed). Python 3.11.
- `frontend/` Next.js (App Router, TypeScript) demo page + `ChatWidget`. Node >= 18.18.
- `eval/` data-driven eval harness (JSONL test sets). `docs/chatbot/` decisions + bug diary.

**The knowledge base is the real Grovator ESP32 IoT Gateway dataset** (`backend/knowledge_src/hardware/*.json`, rendered into documents by `app/rag/hardware.py`; nothing is hardcoded per sensor). The JWT claim shape (`sub`, `org_id`) is assumed. The old dummy courses/lessons/blocks are only a test fixture (`backend/tests/fixtures/knowledge_synthetic/`); the mechanics suites and `eval --corpus synthetic` run on it, `tests/test_hardware.py` and the default eval run on the real dataset. Do not present the fixture or the JWT shape as real Grovator data.

## Setup (first time)
```bash
cd backend
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env     # user must add ANTHROPIC_API_KEY themselves; set DEMO_MODE=true, QDRANT_URL=memory, REDIS_URL=memory
cd ../frontend && cp .env.example .env.local && npm install   # set NEXT_PUBLIC_CHATBOT_API_URL to the backend URL
```
Windows: use `.venv\Scripts\python` instead of `.venv/bin/python`.

## Run
```bash
cd backend && .venv/bin/python -m uvicorn app.main:app --port 8001   # port 8000 is often taken
cd frontend && npm run dev                                           # http://localhost:3000
```
No API key? `uvicorn scripts.serve_fake:app --port 8765` runs the real app with a deterministic fake LLM (dev/E2E only).

## Test (run these before claiming anything works)
```bash
cd backend  && .venv/bin/python -m pytest -q                      # ~1,300 tests, no network/LLM needed
cd backend  && .venv/bin/python ../eval/run_eval.py --mode offline  # deterministic security + retrieval gates
cd frontend && npx tsc --noEmit && npx vitest run                 # typecheck + ~22 unit tests
# browser E2E (needs the fake backend on :8765; rebuild first):
cd frontend && NEXT_PUBLIC_CHATBOT_API_URL=http://localhost:8765 npx next build && node e2e/run.mjs
# live (uses real Anthropic quota; paced by --pace):
cd backend  && .venv/bin/python ../eval/run_eval.py --mode live
```

## Where things live (backend/app)
`chat/` pipeline (`service.py` is the entry), router shortcut, semantic cache, prompt building · `guardrails/` input rules, output guard, PII · `rag/` chunking, hybrid retriever, compression · `memory/` Redis sessions · `content/` page catalog · `core/` auth, rate limits, budgets, usage · `api/` routes · `llm/` Anthropic client + all prompts (`prompts.py`).

- **Block sheet** (`backend/knowledge/blocks/*.yaml`, 201 blocks, regenerate with `python -m ingest.import_block_sheet`): category / sub-category / palette order, no code. `chat/appkb.py: _block_catalog_answer` answers where / which / what-does; task questions go to retrieval (keyword matching of tasks to sensors was wrong). Tests: `tests/test_block_palette.py`.

- **Student safety** (D100): rules in `backend/config/safety.yaml` -> `guardrails/safety.py` -> `done.warnings` (OFF by default since the user removed the reminder lines: `SHOW_SAFETY_WARNINGS=false`; the widget no longer renders them); `DANGEROUS_ACTIVITY` in `guardrails/input.py` refuses mains / live wire / battery-abuse requests with a fixed reply. Add or edit warnings in the YAML, no code change. Tests: `tests/test_safety.py`.

- **Model-answer clean-up** (27 Nov live test, `tests/test_live_findings.py`): `service._tidy` trims answers cut at max_tokens (`format.trim_cut_off`) and turns LaTeX into plain text; `service._block_guard` checks every block name against the block sheet (`appkb.unknown_block_names`), retries once with the real names, then drops lines that still invent one. "How do I write/run/save code" gets a fixed honest reply (`appkb.editor_howto`) until real editor steps are documented. The ESP32 rows' interface comes from the gateway JSON (`ingest/sync_esp32_from_gateway.py`).

- **Template coverage** (28 Nov, `tests/test_template_coverage.py`): the sensor about / connect / voltage templates in `appkb._catalog_answer` answer only when EVERY word of the question is covered (`uncovered_words`: the template's vocabulary `_ABOUT_WORDS` / `_CONNECT_WORDS` / `_VOLT_WORDS`, a known name, or `_FILLER`). Leftover words ("used in", "made of", "battery") go to the model. Never go back to a deny-list of excluded words; if a plain wording falls through, add its words to the vocabulary.

- **Compact history** (29 Nov, `tests/test_compact_history.py`): `service._compact_history` sends the LAST turn in full (`general_history_tokens`), earlier turns as question + first sentence of the answer (`_gist`), plus the free extractive session summary ("EARLIER IN THIS CHAT"). A rewrite request does not resend the previous answer in the history (it is in the note). Measured 19% fewer prompt tokens over a 10-turn session.
- **Leak guard**: a phrase in double quotes in a prompt is a scripted reply (`output._secret_shingles`), so saying it is not a prompt leak.

- **Grovator FAQ** (30 Nov, `tests/test_faq.py`): `backend/knowledge/faq/platform.yaml` + `block_code.yaml` (219 student questions from Grovator's two question sheets; `blocks:` are validated against the block sheet). `chat/faq.py`: `match` answers from the file (0 tokens) only when every content word of the question is in one sheet question; otherwise `related` sends the nearest 3 entries to the model as "GROVATOR FAQ" notes. Never an entry about a different sensor (`appkb._other_sensor`). Edit answers in the YAML; add wordings with `also:`. `status: needs_content` marks answers Grovator still has to confirm.
- **Turn token budget** (30 Nov, `tests/test_turn_budget.py`): one answer costs at most `TURN_TOKEN_BUDGET` (1,000) Claude tokens, input + output, all calls. tiktoken undercounts Claude by ~1.6-1.7x, so `chat/budget.py` scales estimates (`TOKEN_ESTIMATE_FACTOR`, default 1.8). `service._fit_general` cuts in order: older turns (their questions stay under EARLIER), kit pin lists, extra FAQ entries, last answer, summary, then each sensor record from its end (what it is + block names kept). The output is capped through `llm_client.OUTPUT_CAP`. A retry (block / fact / pin guard) runs only if it fits; otherwise only the bad lines or sentences are dropped (`_drop_sentences`). The wiring rows are sent only for wiring / power / kit / not-working questions (`appkb._NEEDS_WIRING`). Live 30 Nov: 617-904 per model answer (was 805-2,018).
- **No talk about the prompt** (30 Nov, `tests/test_precise_30nov.py`): `format.strip_meta` (run in `service._tidy`) turns "the context I have is cut off / in my notes / since the context is empty" into "I don't have that information yet" + where to look. The retrieval CONTEXT is never empty (`prompting.MIN_CONTEXT`, `compress.build_context` keeps the best hit cut to size). A one-word sensor name ("alcohol") is that sensor (`appkb.bare_word_sensor`), never a router rewrite of the chat. "X and what is Y" is split into two questions (`splitter`), so an off-topic half gets the off-topic reply.
- **Follow-up chain** (30 Nov, `tests/test_followup_chain.py`): the session stores the sensor being discussed (`SessionState.sensor`, "-" = moved on to a block/lesson); "it" means that sensor (`service._last_sensor`), never one named in the bot's own answers. "it with the buzzer" keeps both. An FAQ question without "it/this" never answers a question with one (`faq._PRON`). Uses / how it works / made of / advantages get a general-knowledge note on the record path (`_GENERAL_KIND`). A near-miss block name is corrected to the real title (`appkb.fix_near_block_names`: same verb, by spelling or by words within the named sensors' blocks) before any retry or line drop. "X or Y?" is not a yes/no question (`format.is_yes_no`); numbered lists are renumbered after a dropped line.
- **Ideas and problem statements** (1 Dec, `tests/test_project_ideas.py`): `ANSWER_SYSTEM` splits kit facts (pins, voltages, wiring, block names, code: CONTEXT only, enforced by the guards) from general knowledge (what it is, how it works, uses, examples, ideas: answer directly, never "check the docs"). "Examples / applications / projects / what can I build" with named sensors (`service._IDEAS`, typo tolerant) gets `IDEAS_NOTE` placed BEFORE up to 4 short records (a note at the end was cut by the turn budget). A real-world problem with no sensor named (`_PROBLEM`) gets `IDEAS_SYSTEM` + the whole compact parts list (`appkb.part_names`, ~155 tokens; embeddings ranked the right sensor 33rd for "parking", so the model picks). "how does it work" is explained by the model, not the "What it is" card (`appkb._HOW_WORKS`). "no tell me" / "pleaseeee" re-asks the previous question (`_INSIST`). An answer that only says "look elsewhere" to a non-kit question gets one direct retry (`is_deflection`). Sensor names split in two ("ultra sonice") are matched (`appkb.detect`).
- **Tutor follow-ups** (1 Dec, `tests/test_tutor_followups.py`): routes added in `service._run` for follow-ups the fixed cards could not answer. "Which sensor measures distance" (`appkb.capability`) reads each sensor's own description (never the last sensor of a list; no match -> the model picks from `part_names`). "How do I create these / lets build the second one / how to build a parking sensor" (`service._BUILD`, `_build_guide`) gives a short guide (`BUILD_SYSTEM`: parts + wiring, 5-7 real block steps, test) from `appkb.build_notes` (BLOCKS first, so the budget never cuts Start/Repeat/If), without chat history; `keep_real_block_steps` drops steps that are not real blocks; "these projects" after an ideas list gives each idea's parts and blocks for 0 tokens (`ideas_parts`); the chosen idea comes from `idea_choice`; a project named by its purpose finds its sensors (`sensors_for_project`). "you are not answering properly" gets only "Sorry about that." (`_COMPLAINT`, 0 tokens). Replies point to "your teacher", never to "the kit documentation / datasheet" (`format.teacher_pointer`, fixed replies reworded). A one-item numbered list loses its "1." (`format.unnumber_single`). A bare "I don't have that information yet" is never `grounded`.
- **No page awareness** (D102): the bot does not use the open page; `page` is accepted and ignored. Follow-ups use the conversation (`service._last_sensor`). Do not re-add page pinning without asking.

## Application assistant (backend/knowledge/, newest layer; the live KB is GENERIC: sensors, kits, blocks, no application)
- Files, not code: `backend/knowledge/{applications,sensors,blocks,kits,media}/*.yaml` (+ `GAPS.md`). Models in `knowledge/models.py`; `python -m knowledge.validate`, `python -m ingest.run`. Adding content = adding files. Read `knowledge/GAPS.md` before answering questions about pins/kits: it lists conflicts (I2C vs UART sensor, ESP32 kit vs Grovator controller) and what is NOT documented.
- `chat/appkb.py` builds wiring tables, block stack, code, thresholds, FAQ, "not documented" answers in code (0 tokens); `service._general` handles general technology questions (GENERAL_SYSTEM). Prompts: `backend/config/system_prompt.yaml` (answer <= 200 tokens, asserted).
- Never invent a mapping between the pulse oximeter and the Grovator controller; never call SpO2/BPM accurate; the health note is appended in code.
- The pulse oximeter lesson is a fixture (`backend/tests/fixtures/knowledge_app`, `eval/questions_lesson.yaml`); `tests/test_generic_kb.py` guards that the live KB has no lesson text.
- Eval: `backend/.venv/bin/python -m eval.run --offline` (deterministic, free) and without `--offline` (live). Tests pin `APP_KNOWLEDGE_DIR=""`, `HISTORY_TURNS=2`, `TOKEN_ESTIMATE_FACTOR=1.05` (FakeLLM counts with tiktoken); `tests/test_appkb.py` turns the application assistant on.

## Hardware conversation (gateway dataset)
- `rag/hardware.py` generates docs (device guide, interface, wiring rules, concepts) plus an alias index; `chat/service.py` keeps the sensor in focus (`SessionState.focus`) so "it / what next / where does VCC go" find the right page, asks a clarifying question when "the sensor" is ambiguous, and `guardrails/output.unsupported_pins` blocks any GPIO number not present in the retrieved records (one strict retry first).
- Pre-written answers (D87): `chat/canned.py` renders what/connect/pins answers from the JSON for plain questions, 0 tokens. Keep the matcher STRICT (a wrong template is worse than a model call); tests pin ENABLE_CANNED off except `test_canned.py`, and the eval's output-guard suite builds its service with `canned=False`.
- Token path for a known sensor (D81-D85): direct lookup of 2 sections of that device's guide, no chat history, question rewritten with the device name, answer reusable across students. Section headings in `render_device` are matched by `_SECTION_INTENTS` in `chat/service.py`: rename both together.
- The dataset has no software/code/expected-output/troubleshooting facts: each device guide says so explicitly, and the bot must say "not documented" rather than invent. Do not add such facts unless they come from real Grovator documentation.

## Rules that matter (learned the hard way, see `docs/chatbot/BUGS.md`)
- **Never commit secrets.** `.env*` is gitignored except `.env.example`. Never put the Anthropic key in the frontend or in any tracked file. Never log raw user messages.
- **Security is enforced in code, not prompts.** Identity comes only from the JWT (`core/auth.py`); organisation-specific content is filtered by `org_id` in retrieval (`rag/store.scope_filter`). Every user is a student: a message claiming a staff role is refused (`guardrails/input.PRIVILEGE`).
- **Verify-then-stream**: the answer is checked by the output guard *before* any token is sent. Do not stream raw model output.
- **Tests pin their own env** in `tests/conftest.py` (optimisation flags off, `DEMO_MODE=false`, ...). Scripts in `backend/scripts/` must NOT import `tests.conftest` (it would silently turn optimisations off).
- **Prompt budgets are asserted by tests**: answer prompt <= 200 tokens, router prompt <= 150. Check with `count_tokens` after editing `llm/prompts.py`.
- **Prove a regression test can fail**: when you fix a bug, write the test first, watch it fail, then fix. For safety-critical code, mutate the code (disable the rule) and confirm tests/eval fail. Several earlier "passing" tests were vacuous.
- Retrieval thresholds (`MIN_RETRIEVAL_SCORE`, `GROUNDING_MIN_SUPPORT`, `compress_*`) were calibrated on the small synthetic corpus. Re-calibrate with measurements before changing them; do not guess.
- When adding knowledge docs, set front-matter `title`, `category`, `order` (and `org_id` only for content of one organisation).
- **(Legacy fixture only)** Lesson order is content. If you add, move or rename a lesson, update `courses/learning-path.md` and the `Previous lesson:` / `Next lesson:` lines on its neighbours; `test_every_lesson_page_states_its_previous_and_next_lesson...` fails if they disagree with the `order` front-matter.
- Be honest in reports: say what was and was not run (live Claude vs stubbed), and keep known limitations in `docs/chatbot/BUGS.md`.

## Gotchas
- Local Qdrant/Redis default to in-memory (`memory`): sessions and cache reset on restart.
- `NEXT_PUBLIC_*` is baked in at build time; rebuild the frontend after changing the API URL.
- Node's `fetch("localhost")` can prefer IPv6 while uvicorn binds IPv4; use `127.0.0.1` in Node-side scripts.
- The LLM client is `llm/llm_client.py: AnthropicLLMClient` (REST, no SDK), built with `make_llm(settings)`. Settings: `ANTHROPIC_API_KEY`, `ANTHROPIC_ANSWER_MODEL` / `ANTHROPIC_ROUTER_MODEL` (both claude-haiku-5-5; `settings.answer_model` / `router_model` are read-only aliases). It sends no `temperature` (Haiku 5.5 rejects it) and `thinking: disabled` (hidden thinking would eat the answer's max_tokens; `ANTHROPIC_DISABLE_THINKING`). The key goes in a header only.
- Production mode (`ENVIRONMENT=production`) refuses to start with the default JWT secret, no API key, in-memory stores, `DEMO_MODE`, or localhost CORS. That is intentional.
