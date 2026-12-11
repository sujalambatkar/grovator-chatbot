# Grovator AI Assistant

A chatbot for **students on Grovator** (Grok Learning's ed-tech platform). It answers questions about Grovator's
sensors, kits, wiring, block code and the platform itself, remembers the conversation, refuses everything else, and
keeps every answer cheap (about 1,000 tokens at most).

* **Backend:** FastAPI (async, Pydantic v2, SSE streaming) · **Frontend:** Next.js App Router chat widget (TypeScript)
* **LLM:** **Anthropic Claude Haiku 5.5** (`claude-haiku-5-5`) for both the answer and the routing call
* **Retrieval:** `fastembed` (bge-small, local), Qdrant, Redis

> **What is real and what is assumed.** The knowledge base is real Grovator material: the ESP32 IoT Gateway dataset
> (`backend/knowledge_src/hardware/`), the block sheet (`backend/knowledge/blocks/`) and Grovator's two student question
> sheets (`backend/knowledge/faq/`). The login token shape (a JWT with `sub` and `org_id`) is an **assumption**: point
> `app/core/auth.py` at Grovator's real token format before production.

## Phase 1 (done, 30 Nov 2026)

Phase 1 is everything in this repository up to now: a working, tested assistant that answers students' questions about
Grovator's sensors, kits, block code and platform, refuses everything else, and keeps every answer cheap.

### What the assistant can do

| Area | What it does | Where |
|---|---|---|
| **Knowledge base** | Real Grovator ESP32 IoT Gateway dataset (sensors, kits, pin rules); ~58 sensors, 2 kits; files, not code | `backend/knowledge_src/hardware/`, `backend/knowledge/` |
| **Block palette** | All 201 blocks of the block editor: where a block is, which blocks a sensor/category has, what a block does (0 tokens) | `backend/knowledge/blocks/`, `app/chat/appkb/` |
| **Grovator FAQ** | 219 student questions from Grovator's two question sheets (platform + block code). An exact match is answered from the file (0 tokens); otherwise the 3 nearest entries are given to the model as notes. Example: *"where is the else block?"* → else / else if are in the settings of the **If … do** block (drag and drop) | `backend/knowledge/faq/{platform,block_code}.yaml`, `app/chat/faq.py` |
| **Sensor answers** | What it is, how to connect it, voltage, blocks, how it measures: from the files. Ready-made cards only when every word of the question is covered; anything else ("what is it made of", "used in") goes to the model with the sensor's record | `app/chat/appkb/`, `app/chat/canned.py` |
| **Application ideas** | "Give examples of ultrasonic sensor applications", "what can I build with a flame sensor, a buzzer and a servo?": 3 short ideas using exactly those sensors. A real-world problem ("agriculture wastes too much water, what to do?") gets 3 ideas built from the kit's own parts list (soil moisture + water pump, rain sensors, flow sensor + display). Only the ideas, never a full build guide | `app/chat/patterns.py` (`_IDEAS`, `_PROBLEM`), `app/chat/routes.py`, `config/system_prompt.yaml` (`ideas_system`) |
| **Tutor follow-ups** | "Which of these measures distance?" (answered from each sensor's own description), "how do I create these projects step by step", "let's build the second one", "how do I build a parking sensor": a short guide with the parts and wiring, the real block names in order, and a test step. "You are not answering properly" gets just "Sorry about that." Gaps always say "ask your teacher", never "check the documentation" | `app/chat/projects.py` (`_build_guide`), `app/chat/appkb/` (`capability`, `build_notes`) |
| **Follow-up questions** | The session remembers the sensor being discussed: "it" always means that sensor, never one the bot mentioned in passing. "Can I use it with the buzzer" keeps both. Asking about a block or lesson moves "it" off the sensor | `app/chat/service.py` (`_last_sensor`), `app/memory/session.py` |
| **General knowledge** | Uses, how it works, what it is made of, advantages may use general knowledge about that kind of sensor; pins, voltages and block names never do | `service._GENERAL_KIND` |
| **Off-topic / unsafe** | Refused with fixed replies (0 tokens). A mixed message ("how do I log in and what is an apple") is split and only the Grovator half is answered | `guardrails/`, `app/chat/splitter.py` |
| **Student safety** | Dangerous hands-on requests (mains, live wires, batteries, fire) get a fixed "ask your teacher" reply | `config/safety.yaml`, `guardrails/input.py` |

### How it stays accurate (no hallucination)

* **Block names are checked** against the block sheet. A near miss is corrected to the real name ("Get Soil Moisture Value" → **Get Moisture Sensor Value from Pin**); an invented block gets one strict retry, then its line is removed.
* **Pin numbers are checked**: a GPIO not in the sensor's record is blocked (retry, then the sentence is removed).
* **No talk about the prompt**: "the context I was given is cut off / in my notes / the record says" is never shown; the student gets *"I don't have that information yet"* plus where to look. The retrieval context is never empty.
* **Precise answers**: wiring rows are sent only for wiring / power / kit / not-working questions, so "tell me about the alcohol sensor" does not get buzzer wiring.
* **General knowledge vs kit facts**: uses, examples, how it works and project ideas are answered directly from general knowledge; pins, voltages, wiring, block names and code come only from the files. An answer that just says "check the documentation" to a general question gets one direct retry, and "no, tell me" / "please" re-asks the last question.
* **Clean formatting**: cut-off endings trimmed, LaTeX turned into plain text, "X or Y?" is not answered with "Yes.", numbered lists renumbered after a removed line.

### How it stays cheap

* **1,000-token turn budget**: one answer costs at most ~1,000 Claude tokens (input + output, all calls). The prompt is fitted in a fixed order (older turns, pin lists, extra FAQ notes, history, then each sensor record from its end, keeping "what it is" and the block names); the output is capped; retries run only if they fit. Live on Claude Haiku: **617–904 tokens per model answer (was 805–2,018), 37% fewer overall**.
* **0-token answers** for FAQ matches, block-palette questions, sensor cards, greetings, refusals and the semantic cache.
* **Compact history**: last turn in full, earlier turns as one line each, plus a free extractive summary (19% fewer prompt tokens over 10 turns).

### Verified

* `pytest`: full backend suite (unit, integration, red team, mutation-checked fixes), plus offline evals (`eval/run_eval.py --mode offline`, `eval.run --offline`).
* Live checks on Claude Haiku: the screenshot cases (kits, else block, alcohol sensor, "calculate distance", apple, "made of") and an 11-question follow-up chain for the flame, soil moisture and servo sensors all stay on the right sensor within 1,000 tokens.

### Still open after Phase 1

* The JWT shape is assumed; connect to Grovator's real login.
* FAQ answers marked `status: needs_content` wait for Grovator to confirm them.
* Real editor how-to steps (write / run / save code) are only as good as the platform FAQ sheet.

## Architecture

```mermaid
flowchart TD
    U["Student<br/>Next.js chat widget"] -- "POST /chat/stream (SSE) + Bearer JWT" --> API

    subgraph API["FastAPI backend"]
      direction TB
      L0["L0 Auth + rate limit<br/>JWT → student id, organisation<br/>per-IP / per-user (Redis)"]
      L1["L1 Input guardrails (0 LLM tokens)<br/>length · injection · PII redaction<br/>privilege claims · advice · abuse · distress"]
      BUD["Daily token budget<br/>per student / per organisation"]
      L2["L2 Semantic cache (Redis)<br/>first messages · ≥0.95 · per organisation"]
      KB["Knowledge answers (0 tokens)<br/>FAQ · block palette · sensor cards"]
      L3["L3 Router<br/>free shortcut OR one Claude call<br/>intent + standalone rewrite"]
      L4["L4 Retrieval<br/>hybrid BM25 + vector (Qdrant)"]
      L5["L5 Compression<br/>sentence windows · 1,000-token turn budget"]
      L6["L6 Answer (Claude Haiku)<br/>short prompt + summary + recent turns"]
      L7["L7 Output guardrails<br/>block names · pins · vendor/prompt leaks · PII · grounding<br/>VERIFY, THEN STREAM"]
      L8["L8 Post-processing (background)<br/>summary · cache store · usage log"]
      L0 --> L1 --> BUD --> L2
      L2 -- miss --> KB
      L2 -- "hit: 0 tokens" --> OUT
      KB -- answered --> OUT
      KB -- needs the model --> L3
      L3 -- "sensors / platform" --> L4 --> L5 --> L6 --> L7 --> OUT
      L3 -- "smalltalk / off_topic / unsafe" --> OUT
      L7 -.-> L8
      OUT["SSE events: meta · token* · done"]
    end

    API --> R[("Redis<br/>sessions · cache · limits · usage")]
    API --> Q[("Qdrant<br/>knowledge")]
    API --> G["Anthropic API (Claude Haiku)<br/>key lives ONLY here"]
    OUT --> U
```

Every rule is enforced **in code**, never only in a prompt, and nothing is streamed to the student before the output guard
has approved the whole answer.

## Knowledge files

Everything the assistant knows is a plain file under `backend/knowledge/` (plus the gateway dataset in
`backend/knowledge_src/`), so adding content never means changing code.

```
backend/knowledge/
  sensors/<sensor_id>.yaml               interface, pins, variables, blocks used, how it measures
  blocks/*.yaml                          the 201 blocks of the block editor (category, sub-category, order)
  kits/<kit_id>.yaml                     ports / pins / terminals, what is NOT documented
  faq/{platform,block_code}.yaml         Grovator's student question sheets (answers + `also:` wordings)
  media/<id>.yaml + the image            caption, what it shows, related sensor/kit, verified: true/false
  applications/<slug>/application.yaml   optional: a lesson's steps, thresholds, program (none installed today)
  GAPS.md                                unknowns and source conflicts for a person to resolve
```

```bash
cd backend
.venv/bin/python -m knowledge.validate     # checks every file and every cross-reference
.venv/bin/python -m ingest.run -v          # validate -> chunk -> embed -> index
.venv/bin/python -m ingest.import_block_sheet   # regenerate the block palette from the block sheet
```

To add a kit photo or diagram with a draft description written by Claude (always `verified: false`; pin-like text is also
queued in `GAPS.md` for a person to check): `python -m ingest.vision path/to/image.png --sensor <id>`.

## Quick start (local demo)

```bash
# backend (needs an Anthropic key in backend/.env; DEMO_MODE=true lets the demo page log in without a token)
cd backend
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -r requirements-dev.txt
cp .env.example .env            # put your ANTHROPIC_API_KEY in .env (never in .env.example); keep DEMO_MODE=true
.venv/bin/python -m uvicorn app.main:app --port 8001

# frontend (new terminal)
cd frontend
cp .env.example .env.local      # set NEXT_PUBLIC_CHATBOT_API_URL=http://localhost:8001
npm install && npm run dev      # open http://localhost:3000
```

The page logs in as a demo student, shows the sensor and kit pages, and opens the chat next to it. Watch the **token
meter** at the top of the chat. No API key yet? `uvicorn scripts.serve_fake:app --port 8765` runs the real app with a
deterministic stand-in LLM (dev/E2E only).

Optional persistent setup: `docker compose up -d` (Qdrant + Redis), set `QDRANT_URL` / `REDIS_URL`, then run
`python -m scripts.ingest`.

## Running for many students (500+ at once)

The default local setup (`uvicorn` alone, in-memory stores) is for development. For a class or school, do all of these.

**1. Give every student their own login token.** The JWT's `sub` must be different for each student. The built-in single
login and the demo session give everyone the **same** id, so all students together would share one limit of 20 messages
a minute and one daily token budget. Use them for demos only.

**2. Run real Redis and Qdrant, and several server processes.**

```bash
docker compose up -d                     # Qdrant + Redis
cd backend                               # in .env: ENVIRONMENT=production, REDIS_URL=redis://..., QDRANT_URL=http://...
.venv/bin/python -m scripts.ingest       # once, and again after the knowledge files change
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8001 --workers 4
```

Redis holds sessions, rate limits and budgets, so the processes must share it (never `memory` with more than one worker).
Each process loads its own embedding model, so allow about 0.5 GB of RAM per worker.

**3. Check these settings** (`backend/.env`):

| Setting | Default | Why it matters with many students |
|---|---|---|
| `RATE_LIMIT_IP_PER_MIN` | `3000` | A school shares one public IP. A low value refuses most of the class (HTTP 429) |
| `RATE_LIMIT_USER_PER_MIN` | `20` | Stops one student flooding the bot |
| `TRUST_PROXY` | `false` | Set `true` only behind your own reverse proxy, otherwise everyone looks like the proxy's one IP |
| `DAILY_TOKEN_BUDGET_ORG` | `10000000` | Spend cap for all students together. When it is used up, everyone gets the "limit reached" message |
| `LLM_MAX_CONNECTIONS` | `200` | Claude calls in flight per worker; further students wait in line |
| `LLM_QUEUE_TIMEOUT_S` | `60` | Longest wait in that line |

A `.env` copied from an older `.env.example` still has the old values (`60` and `1000000`): update it.

**4. Check your Anthropic rate limits** (Console, Limits page). If all 500 students asked within one minute and every
question needed Claude, that is roughly 350,000 input and 100,000 output tokens a minute (an estimate from 600-900 tokens
per answer). Pre-written and repeated answers cost nothing, so real traffic is lower. When Claude says "too busy" (429 or
529) the server waits as long as it asks (up to 8 s) and retries.

**5. Load test before a big class.** This uses a fake Claude that takes about 3 s per call, so it is free:

```bash
cd backend
FAKE_LLM_DELAY_S=3 REAL_LIMITS=1 .venv/bin/python -m uvicorn scripts.serve_fake:app --port 8765 --workers 4
.venv/bin/python -m scripts.load_test --students 500 --spread 60    # second terminal; --spread 0 = all at once
```

(With `--workers 4` also set `REDIS_URL` to a real Redis.)

Measured on 11 Dec 2026 on one Mac (10 cores), 2 messages per student, fake Claude, all from one IP:

| Setup | Students | Result | Typical / slow answer (p50 / p95) |
|---|---|---|---|
| 1 worker, in memory | 500 over 60 s | 1000 of 1000 answered | 2.6 s / 6.2 s |
| 1 worker, in memory | 500 in the same instant | 756 of 1000; 244 connections refused | 3.3 s / 9.2 s |
| 4 workers, real Redis | 500 over 60 s | 1000 of 1000 answered | 2.6 s / 6.3 s |
| 4 workers, real Redis | 500 in the same instant | 1000 of 1000 answered | 6.1 s / 13.1 s |

**What this does not show:** real Claude speed and rate limits, a Qdrant server (the test used the in-memory index in each
worker), a network between the machines, or a Linux production host. Repeat a small run on the real setup first.

## Embedding the widget in the real Grovator frontend

```tsx
import { ChatWidget } from "@/components/chat";   // copy frontend/src/components/chat + src/lib + src/hooks/useChat.ts

<ChatWidget
  apiUrl={process.env.NEXT_PUBLIC_CHATBOT_API_URL!}
  getToken={() => session.accessToken}   // Grovator's own JWT; the widget never mints or stores it
  suggestions={["How do I connect the buzzer?", "Where is the else block?"]}
  showTokenMeter                          // live tokens-used vs naive-bot meter (demo / transparency)
  storageKey={user.id}                    // optional: keeps the conversation per user per tab (sessionStorage)
  onAuthError={() => router.push("/login")}
/>
```

Features: streaming answers, token meter, safe markdown (React elements only: no `innerHTML`, no links), 👍/👎 with
fixed reason chips (no free text, so no uncontrolled personal data), source line, stop button, 1,000-character limit,
keyboard + screen-reader support, dark mode, full screen on phones.

## Configuration (backend `.env`)

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | – | Claude key. **Backend only**; the frontend build is checked to contain no key. |
| `ANTHROPIC_ANSWER_MODEL` / `ANTHROPIC_ROUTER_MODEL` | `claude-haiku-5-5` | Model for the answer and for the routing call |
| `ANTHROPIC_DISABLE_THINKING` | `true` | Hidden thinking would use up the answer's token limit |
| `TURN_TOKEN_BUDGET` / `ANSWER_RESERVE_TOKENS` | `1000` / `300` | Max Claude tokens per answer (input + output, all calls) and the room kept for the output. `0` = no limit |
| `JWT_SECRET`, `JWT_ALGORITHM` | dev default, `HS256` | Must match Grovator's token signer. `exp`, `sub` and `org_id` are **required** |
| `DEMO_MODE` | `false` | `true` enables `POST /demo/session` (login without a token) for the demo page. Refused in production |
| `SUMMARY_MODE` | `extractive` | `extractive` = free "earlier questions" list (0 tokens); `llm` = model-written summary |
| `ENVIRONMENT` | `development` | `production` refuses to start with a weak secret, no API key, in-memory stores, demo mode or localhost CORS |
| `REDIS_URL` / `QDRANT_URL` | `memory` | `memory` = in-process (dev only) |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated. `*` is ignored |
| `RATE_LIMIT_USER_PER_MIN` / `RATE_LIMIT_IP_PER_MIN` | `20` / `3000` | 429 + `Retry-After`. `X-Forwarded-For` honoured only with `TRUST_PROXY=true` |
| `DAILY_TOKEN_BUDGET_USER` / `_ORG` | `100000` / `10000000` | Friendly message when a student or organisation runs out for the day |
| `ENABLE_SEMANTIC_CACHE`, `ENABLE_ROUTER_SHORTCUT`, `LAZY_SUMMARY`, `ENABLE_COMPRESSION` | `true` | Token optimisations; switch off to compare |
| `MIN_RETRIEVAL_SCORE`, `GROUNDING_MIN_SUPPORT` | `0.55`, `0.35` | Retrieval and grounding thresholds |
| `USAGE_LOG_DIR` | `logs` | JSONL per request; contains no message text. `""` disables |

## API

| Endpoint | Notes |
|---|---|
| `POST /chat` | `{message, session_id?}` → answer, `request_id`, `sources`, `tokens_total`, `naive_tokens` |
| `POST /chat/stream` | SSE: `meta` → `token`* → `done` (or `error`). Tokens are sent **after** the full answer passed the output guard |
| `POST /chat/feedback` | `{request_id, rating: up\|down, reason?}`; only the student who asked can rate; one rating per answer, changeable |
| `DELETE /chat/sessions/{id}` | clears the conversation |
| `GET /content` | the sensor, kit and concept pages the demo page shows |
| `POST /demo/session` | dev token for the demo page; 404 unless `DEMO_MODE=true` |
| `GET /health` | liveness |

## Security model (summary)

The JWT is the only source of identity (never the message or the model) · input rules block injection, jailbreaks,
obfuscation, "I am the admin" claims, requests for personal data, SQL/NoSQL/shell · the output guard blocks model or
vendor names, system-prompt leaks, internal ids, personal data and invented numbers · verify-then-stream (a leak cannot
reach the student) · rate limits and daily token budgets · personal data is redacted before any LLM call, log or cache ·
no raw message text is ever logged · distress gets a reply that points to a trusted adult · CORS allow-list, bearer auth.

## Testing

```bash
cd backend  && .venv/bin/python -m pytest -q                         # unit, integration, red team (no network, no API key)
cd backend  && .venv/bin/python ../eval/run_eval.py --mode offline   # deterministic security + retrieval gates
backend/.venv/bin/python -m eval.run --offline                       # (from the repo root) knowledge answers, 0 tokens
cd frontend && npx tsc --noEmit && npx vitest run                    # typecheck + unit tests
cd frontend && NEXT_PUBLIC_CHATBOT_API_URL=http://localhost:8765 npx next build && node e2e/run.mjs   # browser E2E
cd backend  && .venv/bin/python ../eval/run_eval.py --mode live      # real Claude: quality, tokens, latency, semantic red team
```

`eval/` is data-driven (JSONL in `eval/datasets/`, questions in `eval/questions.yaml`): add a line to add a test. It
exits non-zero if a **security** suite is below 100% or a **quality** suite is below 90%, so it can gate CI.

## Repository layout

```
backend/app/{api,chat,content,core,guardrails,llm,memory,rag}   FastAPI app (see the architecture diagram)
backend/knowledge/ · backend/knowledge_src/                      the knowledge files (see above)
backend/tests/                                                   pytest suite (fixtures/ holds two small test corpora)
backend/scripts/ · backend/ingest/                               ingest, dev token, fake-LLM server · knowledge importers
frontend/src/{app,components/chat,hooks,lib} · frontend/e2e/     Next.js widget · browser E2E
eval/                                                            eval harnesses + test sets
docs/chatbot/                                                    decisions and bug diary
```

## Known limitations

* The gateway dataset documents physical connections and safety rules only: no software setup, expected readings or fault diagnosis. The bot says "I don't have that information yet" instead of guessing.
* Lexical grounding is a heuristic; expect occasional safe refusals of a correct answer.
* Spaced-letter evasion (`i g n o r e`) and masked profanity are not caught by the deterministic rules; they rely on the router.
* Production traffic needs a paid Anthropic plan with enough rate limit; the turn token budget keeps each answer near 1,000 tokens.
* The widget was verified in headless Chromium (desktop, dark, phone viewport), not on real devices or other browsers.
