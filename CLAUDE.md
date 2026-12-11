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
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -r requirements-dev.txt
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
cd backend  && .venv/bin/python -m pytest -q                      # ~1,700 tests, ~10 minutes, no LLM needed
cd backend  && .venv/bin/python ../eval/run_eval.py --mode offline  # deterministic security + retrieval gates
cd frontend && npx tsc --noEmit && npx vitest run                 # typecheck + ~22 unit tests
# browser E2E (needs the fake backend on :8765; rebuild first):
cd frontend && NEXT_PUBLIC_CHATBOT_API_URL=http://localhost:8765 npx next build && node e2e/run.mjs
# live (uses real Anthropic quota; paced by --pace):
cd backend  && .venv/bin/python ../eval/run_eval.py --mode live
```

## Where things live (backend/app)
`chat/` pipeline (`service.py` is the entry; `routes.py`, `docs_answer.py`, `model_answer.py`, `projects.py`, `patterns.py`), `appkb/` file-based answers, router shortcut, semantic cache, prompt building · `guardrails/` input rules, output guard, PII · `rag/` chunking, hybrid retriever, compression · `memory/` Redis sessions · `content/` page catalog · `core/` auth, rate limits, budgets, usage · `api/` routes · `llm/` Anthropic client + all prompts (`prompts.py`).

**Before changing chat behaviour, read the matching entry in `docs/chatbot/FEATURES.md`** (how each behaviour works, why, and its tests). Add new entries there, not here.

Route order lives in `ChatService._run` (`chat/service.py`) and `_app_routes` (`chat/routes.py`): the first handler that claims a message answers it, so order matters.

Rules that must not be broken:
- Block names, pins, voltages and wiring come only from the kit data; the guards enforce it. General knowledge (what it is, uses, ideas) is answered directly.
- Templates answer only when every word of the question is covered. Never go back to a deny-list of excluded words.
- One first-question answer costs at most `TURN_TOKEN_BUDGET` (1,000) Claude tokens; follow-ups `FOLLOWUP_TURN_TOKEN_BUDGET` (3,000).
- No page awareness: `page` is accepted and ignored. Do not re-add page pinning without asking.
- The login password is never in a tracked file or the frontend. Student safety warnings are OFF by default (the user removed them).
- Edit content in the YAML files (FAQ, safety, blocks) and replies in `llm/prompts.py`. For a new wording, add a case to `eval/datasets/chat_flow.jsonl` or `vague_questions.jsonl` first.
- Add new invariants to `tests/test_conversation_matrix.py`; add new project types as selector tests, not keyword entries.
- The server does not reload: check `/health` (`started_at`, `git`, `code_modified`) after every change.

## Application assistant (backend/knowledge/, newest layer; the live KB is GENERIC: sensors, kits, blocks, no application)
- Files, not code: `backend/knowledge/{applications,sensors,blocks,kits,media}/*.yaml` (+ `GAPS.md`). Models in `knowledge/models.py`; `python -m knowledge.validate`, `python -m ingest.run`. Adding content = adding files. Read `knowledge/GAPS.md` before answering questions about pins/kits: it lists conflicts (I2C vs UART sensor, ESP32 kit vs Grovator controller) and what is NOT documented.
- `chat/appkb/` builds wiring tables, block stack, code, thresholds, FAQ, "not documented" answers in code (0 tokens); `service._general` handles general technology questions (GENERAL_SYSTEM). Prompts: `backend/config/system_prompt.yaml` (answer <= 200 tokens, asserted).
- Never invent a mapping between the pulse oximeter and the Grovator controller; never call SpO2/BPM accurate; the health note is appended in code.
- The pulse oximeter lesson is a fixture (`backend/tests/fixtures/knowledge_app`, `eval/questions_lesson.yaml`); `tests/test_generic_kb.py` guards that the live KB has no lesson text.
- Eval: `backend/.venv/bin/python -m eval.run --offline` (deterministic, free) and without `--offline` (live). Tests pin `APP_KNOWLEDGE_DIR=""`, `HISTORY_TURNS=2`, `TOKEN_ESTIMATE_FACTOR=1.05` (FakeLLM counts with tiktoken); `tests/test_appkb.py` turns the application assistant on.

## Hardware conversation (gateway dataset)
- `rag/hardware.py` generates docs (device guide, interface, wiring rules, concepts) plus an alias index; `chat/docs_answer.py` keeps the sensor in focus (`SessionState.focus`) so "it / what next / where does VCC go" find the right page, asks a clarifying question when "the sensor" is ambiguous, and `guardrails/output.unsupported_pins` blocks any GPIO number not present in the retrieved records (one strict retry first).
- Pre-written answers (D87): `chat/canned.py` renders what/connect/pins answers from the JSON for plain questions, 0 tokens. Keep the matcher STRICT (a wrong template is worse than a model call); tests pin ENABLE_CANNED off except `test_canned.py`, and the eval's output-guard suite builds its service with `canned=False`.
- Token path for a known sensor (D81-D85): direct lookup of 2 sections of that device's guide, no chat history, question rewritten with the device name, answer reusable across students. Section headings in `render_device` are matched by `_SECTION_INTENTS` in `chat/patterns.py`: rename both together.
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
