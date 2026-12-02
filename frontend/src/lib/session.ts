/** The signed-in token lives in sessionStorage (this tab only, gone when the tab closes), never localStorage. The password is never stored. */
const KEY = "grokie.token";

function payload(token: string): { exp?: number; sub?: string } | null {
  try {
    const part = token.split(".")[1];
    if (!part) return null;
    return JSON.parse(atob(part.replace(/-/g, "+").replace(/_/g, "/")));
  } catch {
    return null;
  }
}

export function saveToken(token: string): void {
  try { window.sessionStorage.setItem(KEY, token); } catch { /* private mode: the login lasts until reload */ }
}

/** A stored token that has not expired, else null. */
export function loadToken(now = Date.now()): { token: string; sub: string } | null {
  try {
    const t = window.sessionStorage.getItem(KEY);
    if (!t) return null;
    const p = payload(t);
    if (!p?.exp || !p.sub || p.exp * 1000 <= now + 30_000) { window.sessionStorage.removeItem(KEY); return null; }
    return { token: t, sub: p.sub };
  } catch {
    return null;
  }
}

/** Sign out: the token and this user's saved chat leave the tab. */
export function clearSession(): void {
  try {
    window.sessionStorage.removeItem(KEY);
    for (const k of Object.keys(window.sessionStorage)) if (k.startsWith("grovator.chat.")) window.sessionStorage.removeItem(k);
  } catch { /* nothing to clear */ }
}
