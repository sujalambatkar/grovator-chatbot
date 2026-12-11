"""Simulate many students chatting at once, each with their own token. Costs nothing against the fake server:

  FAKE_LLM_DELAY_S=3 REAL_LIMITS=1 uvicorn scripts.serve_fake:app --port 8765
  python -m scripts.load_test --students 500 --spread 60

--spread is the number of seconds the students' first messages are spread over (0 = all in the same instant).
All requests come from one IP, like a school. Exit code 1 if any request failed. Do not point it at a server using the
real Claude unless you mean to spend that quota."""
import argparse
import asyncio
import random
import sys
import time
import uuid
from collections import Counter

import httpx
import jwt

from app.config import get_settings

QUESTIONS = [
    "what is the buzzer?", "how do I connect the buzzer?", "which pins does the ultrasonic sensor use?",
    "I want to build a smart home system, which sensors should I use?", "how can I make a plant watering project?",
    "why is my sensor reading not changing?", "give me an idea for a science fair project with the kit",
    "what is the difference between analog and digital?",
]


async def student(client: httpx.AsyncClient, n: int, a, results: list) -> None:
    s = get_settings()
    token = jwt.encode({"sub": f"load{n}", "org_id": "org1", "exp": int(time.time()) + 3600}, s.jwt_secret, algorithm=s.jwt_algorithm)
    headers, session = {"Authorization": f"Bearer {token}"}, uuid.uuid4().hex
    await asyncio.sleep(random.uniform(0, a.spread))
    for q in random.sample(QUESTIONS, a.questions):
        t0 = time.perf_counter()
        try:
            r = await client.post("/chat", json={"message": q, "session_id": session}, headers=headers)
            status = str(r.status_code)
        except httpx.HTTPError as exc:
            status = type(exc).__name__
        results.append((status, time.perf_counter() - t0))


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8765")
    ap.add_argument("--students", type=int, default=500)
    ap.add_argument("--questions", type=int, default=2, help="messages per student, one after another")
    ap.add_argument("--spread", type=float, default=60)
    a = ap.parse_args()
    results: list[tuple[str, float]] = []
    limits = httpx.Limits(max_connections=a.students, max_keepalive_connections=a.students)
    t0 = time.perf_counter()
    async with httpx.AsyncClient(base_url=a.url, timeout=120, limits=limits) as client:
        await asyncio.gather(*(student(client, i, a, results) for i in range(a.students)))
    took = time.perf_counter() - t0
    times = sorted(t for _, t in results)
    at = lambda q: times[min(len(times) - 1, int(q * len(times)))]
    status = Counter(s for s, _ in results)
    print(f"{a.students} students, {len(results)} requests in {took:.1f}s, status={dict(status)}")
    print(f"latency p50={at(0.5):.2f}s p95={at(0.95):.2f}s max={times[-1]:.2f}s")
    return 0 if set(status) == {"200"} else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
