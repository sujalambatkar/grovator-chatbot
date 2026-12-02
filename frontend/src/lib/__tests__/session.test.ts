import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, authStatus, login } from "../api";
import { clearSession, loadToken, saveToken } from "../session";

function jwt(payload: object): string {
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64(payload)}.sig`;
}

class MemStorage {
  private m = new Map<string, string>();
  getItem(k: string) { return this.m.has(k) ? this.m.get(k)! : null; }
  setItem(k: string, v: string) { this.m.set(k, v); }
  removeItem(k: string) { this.m.delete(k); }
  get length() { return this.m.size; }
  key(i: number) { return [...this.m.keys()][i] ?? null; }
}

beforeEach(() => {
  const st = new MemStorage();
  // Object.keys(window.sessionStorage) must list the stored keys, like the browser's Storage
  const proxy = new Proxy(st, { ownKeys: () => [...(st as unknown as { m: Map<string, string> }).m.keys()], getOwnPropertyDescriptor: () => ({ enumerable: true, configurable: true }) });
  vi.stubGlobal("window", { sessionStorage: proxy });
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("signed-in token", () => {
  it("keeps a token that has not expired and reads the user id from it", () => {
    const t = jwt({ sub: "u123", exp: Math.floor(Date.now() / 1000) + 3600 });
    saveToken(t);
    expect(loadToken()).toEqual({ token: t, sub: "u123" });
  });

  it("drops an expired token (and one about to expire)", () => {
    saveToken(jwt({ sub: "u1", exp: Math.floor(Date.now() / 1000) - 5 }));
    expect(loadToken()).toBeNull();
    saveToken(jwt({ sub: "u1", exp: Math.floor(Date.now() / 1000) + 10 }));
    expect(loadToken()).toBeNull();
  });

  it("ignores garbage", () => {
    saveToken("not-a-jwt");
    expect(loadToken()).toBeNull();
  });

  it("sign out removes the token and the saved chat", () => {
    saveToken(jwt({ sub: "u1", exp: Math.floor(Date.now() / 1000) + 3600 }));
    window.sessionStorage.setItem("grovator.chat.grokie-u1.messages", "[]");
    clearSession();
    expect(loadToken()).toBeNull();
    expect(window.sessionStorage.getItem("grovator.chat.grokie-u1.messages")).toBeNull();
  });
});

describe("login calls", () => {
  afterEach(() => { vi.restoreAllMocks(); });
  const reply = (status: number, body: unknown) => vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(body), { status }));

  it("sends the credentials in the body, returns the token", async () => {
    const f = reply(200, { token: "T", expires_in: 1 });
    expect((await login("http://api.test", "a@b.c", "pw")).token).toBe("T");
    const [url, init] = f.mock.calls[0]!;
    expect(url).toBe("http://api.test/auth/login");
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ email: "a@b.c", password: "pw" });
    expect(String(url)).not.toContain("pw");
  });

  it("a wrong password is a readable error, too many tries says to wait", async () => {
    reply(401, { detail: "Wrong email or password" });
    await expect(login("http://api.test", "a", "b")).rejects.toThrow("Wrong email or password.");
    reply(429, {});
    await expect(login("http://api.test", "a", "b")).rejects.toThrow(/wait/i);
  });

  it("an old backend without /auth/status means no login; an unreachable one is an error", async () => {
    reply(404, {});
    expect(await authStatus("http://api.test")).toEqual({ login_required: false });
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("down"));
    await expect(authStatus("http://api.test")).rejects.toBeInstanceOf(ApiError);
  });
});
