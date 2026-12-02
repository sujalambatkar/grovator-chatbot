"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { ChatWidget } from "@/components/chat";
import { LoginScreen } from "@/components/chat/LoginScreen";
import { ApiError, authStatus, demoSession, login } from "@/lib/api";
import { clearSession, loadToken, saveToken } from "@/lib/session";

const API_URL = (process.env.NEXT_PUBLIC_CHATBOT_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

// Starter questions: each is answered by the kit knowledge (most cost 0 tokens) or starts a project conversation.
const STARTERS = [
  "List all the sensors",
  "How do I connect the alcohol sensor?",
  "I want to build a parking helper",
  "I have a problem statement: a smart home. Which sensors can I use?",
  "Which blocks do I need for the ultrasonic sensor?",
  "What is I2C?",
];

type Phase = "checking" | "login" | "chat" | "error";

/** The whole page: a sign-in screen (when the backend has LOGIN_EMAIL / LOGIN_PASSWORD set), then the full-screen chat. */
export function DemoHost() {
  const [phase, setPhase] = useState<Phase>("checking");
  const [user, setUser] = useState("demo");
  const [error, setError] = useState<string | null>(null);
  const tokenRef = useRef<string | null>(null);
  const getToken = useCallback(() => tokenRef.current, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const st = await authStatus(API_URL);
        if (cancelled) return;
        if (!st.login_required) {   // no login configured: the demo session, as before
          const s = await demoSession(API_URL);
          if (cancelled) return;
          tokenRef.current = s.token; setUser("demo"); setPhase("chat");
          return;
        }
        const saved = loadToken();
        if (saved) { tokenRef.current = saved.token; setUser(saved.sub); setPhase("chat"); } else setPhase("login");
      } catch (e) {
        if (!cancelled) { setError(e instanceof ApiError ? e.message : "Could not reach the assistant."); setPhase("error"); }
      }
    })();
    return () => { cancelled = true; };
  }, []);

  const onLogin = useCallback(async (email: string, password: string) => {
    const r = await login(API_URL, email, password);   // throws a readable ApiError on a wrong password
    saveToken(r.token);
    const saved = loadToken();
    tokenRef.current = r.token; setUser(saved?.sub ?? "user"); setPhase("chat");
  }, []);

  const signOut = useCallback(() => {
    clearSession(); tokenRef.current = null; setPhase("login");
  }, []);

  if (phase === "error") {
    return (
      <div className="notice" role="alert" data-testid="load-error">
        <b>{error}</b>
        <p>Start the backend and check <code>NEXT_PUBLIC_CHATBOT_API_URL</code> ({API_URL}).</p>
      </div>
    );
  }
  if (phase === "checking") return <div className="loading" role="status">Waking up Grokie…</div>;
  if (phase === "login") return <LoginScreen onLogin={onLogin} />;
  return <ChatWidget apiUrl={API_URL} getToken={getToken} storageKey={`grokie-${user}`} suggestions={STARTERS} fullPage title="Grokie" onSignOut={user === "demo" ? undefined : signOut} onAuthError={signOut} />;
}
