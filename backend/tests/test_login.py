"""Single login (3 Dec): the credentials are checked ON THE SERVER (LOGIN_EMAIL / LOGIN_PASSWORD from the environment, never in the code or the frontend);
the page only gets a token after a correct login; the open demo session is closed while a login is configured."""
import jwt
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import create_app
from tests.conftest import FakeLLM

EMAIL, PASSWORD = "user@example.test", "correct-horse-1234"


def make(**over):
    s = Settings(login_email=EMAIL, login_password=PASSWORD, demo_mode=True, jwt_secret="x" * 40, usage_log_dir="", app_knowledge_dir="", **over)
    app = create_app(llm=FakeLLM("x"), settings=s, auto_ingest=False)
    app.dependency_overrides[get_settings] = lambda: s
    return TestClient(app), s


def test_status_says_login_is_required_only_when_configured():
    with make()[0] as c:
        assert c.get("/auth/status").json() == {"login_required": True}
    s = Settings(demo_mode=True, usage_log_dir="", app_knowledge_dir="", login_email="", login_password="")
    with TestClient(create_app(llm=FakeLLM("x"), settings=s, auto_ingest=False)) as c:
        assert c.get("/auth/status").json() == {"login_required": False}


def test_a_correct_login_returns_a_working_token():
    c, s = make()
    with c:
        r = c.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert r.status_code == 200
        tok = r.json()["token"]
        claims = jwt.decode(tok, s.jwt_secret, algorithms=["HS256"])
        assert claims["sub"].startswith("u") and EMAIL not in claims["sub"] and claims["exp"] > 0   # the id never carries the e-mail
        assert c.get("/content", headers={"Authorization": f"Bearer {tok}"}).status_code == 200


def test_the_email_is_not_case_or_space_sensitive():
    c, _ = make()
    with c:
        assert c.post("/auth/login", json={"email": f"  {EMAIL.upper()} ", "password": PASSWORD}).status_code == 200


@pytest.mark.parametrize("email,password", [(EMAIL, "wrong"), ("other@example.test", PASSWORD), ("", ""), (EMAIL, PASSWORD + " ")])
def test_a_wrong_login_is_refused_with_one_message(email, password):
    c, _ = make()
    with c:
        r = c.post("/auth/login", json={"email": email, "password": password})
        assert r.status_code == 401 and r.json()["detail"] == "Wrong email or password"   # never says WHICH part was wrong


def test_repeated_failures_are_rate_limited_then_a_good_login_still_needs_the_wait():
    c, _ = make()
    with c:
        codes = [c.post("/auth/login", json={"email": EMAIL, "password": f"bad{i}"}).status_code for i in range(7)]
        assert codes[:5] == [401] * 5 and codes[5] == 429
        assert c.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 429


def test_the_open_demo_session_is_closed_while_a_login_is_configured():
    c, _ = make()
    with c:
        assert c.post("/demo/session").status_code == 404


def test_no_token_no_chat():
    c, _ = make()
    with c:
        assert c.post("/chat/stream", json={"message": "hi"}).status_code == 401


def test_without_a_configured_login_nobody_can_log_in():
    s = Settings(demo_mode=False, usage_log_dir="", app_knowledge_dir="", login_email="", login_password="")
    with TestClient(create_app(llm=FakeLLM("x"), settings=s, auto_ingest=False)) as c:
        assert c.post("/auth/login", json={"email": "", "password": ""}).status_code == 404


def test_the_password_is_never_in_a_tracked_file():
    """The real password comes from the local .env (never written in this file); no tracked file may contain it. Skipped when there is no local login."""
    import re
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    env = root / ".env"
    m = re.search(r"^LOGIN_PASSWORD=(.+)$", env.read_text(), re.M) if env.exists() else None
    if not m or len(m.group(1).strip()) < 6:
        pytest.skip("no local LOGIN_PASSWORD to look for")
    out = subprocess.run(["git", "grep", "-l", "-F", m.group(1).strip()], capture_output=True, text=True, cwd=root).stdout
    assert out.strip() == "", f"the login password is in a tracked file: {out}"
