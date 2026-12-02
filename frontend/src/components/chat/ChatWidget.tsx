"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ApiConfig } from "@/lib/api";
import { useChat } from "@/hooks/useChat";
import { Composer } from "./Composer";
import { ChatIcon, CloseIcon } from "./Icons";
import { MessageBubble } from "./MessageBubble";
import { TokenMeter } from "./TokenMeter";
import s from "./widget.module.css";

export interface ChatWidgetProps {
  /** Base URL of the Grovator Assistant API (FastAPI). */
  apiUrl: string;
  /** Returns the signed-in user's JWT. */
  getToken: () => string | null | Promise<string | null>;
  title?: string;
  /** Persist the conversation per tab under this key (use the user id). Omit to keep it in memory only. */
  storageKey?: string;
  defaultOpen?: boolean;
  onAuthError?: () => void;
  /** `source` of the content page the user is viewing, so "explain this lesson" works */
  pageId?: string | null;
  /** starter questions shown in an empty chat (make them page-specific) */
  suggestions?: string[];
  /** live tokens-used vs naive-bot meter */
  showTokenMeter?: boolean;
  /** shows a "Sign out" button in the header (full-page mode, when the page has a login) */
  onSignOut?: () => void;
  /** the chat IS the page: always open, fills the window, no launcher button and no close button */
  fullPage?: boolean;
}

// starter chips: each is answered by the application knowledge (most cost 0 tokens)
const SUGGESTIONS = ["How do I connect the alcohol sensor?", "Which sensors use I2C?", "Which blocks do I need for the pulse oximeter?", "Which pins are digital GPIO on the controller?", "What is I2C?"];

export function ChatWidget({
  apiUrl, getToken, title = "Grokie", storageKey, defaultOpen = false, onAuthError, pageId,
  suggestions = SUGGESTIONS, showTokenMeter = false, fullPage = false, onSignOut,
}: ChatWidgetProps) {
  const [open, setOpen] = useState(defaultOpen || fullPage);
  const [focusSignal, setFocusSignal] = useState(0);
  const cfg: ApiConfig = useMemo(() => ({ baseUrl: apiUrl.replace(/\/$/, ""), getToken }), [apiUrl, getToken]);
  const { messages, busy, error, send, stop, newChat, rate, totals, clearError } = useChat(cfg, { storageKey, onAuthError, pageId });
  const endRef = useRef<HTMLDivElement>(null);
  const [showJump, setShowJump] = useState(false);
  const onScroll = useCallback((e: React.UIEvent<HTMLDivElement>) => {   // a "jump to latest" button when the student has scrolled up
    const el = e.currentTarget;
    setShowJump(el.scrollHeight - el.scrollTop - el.clientHeight > 240);
  }, []);

  useEffect(() => { endRef.current?.scrollIntoView?.({ block: "end" }); }, [messages]);
  useEffect(() => {
    if (!open || fullPage) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, fullPage]);

  const toggle = () => { setOpen((o) => !o); setFocusSignal((n) => n + 1); };

  return (
    <div className={fullPage ? s.rootPage : s.root}>
      {open && (
        <section className={fullPage ? s.pagePanel : s.panel} role={fullPage ? "main" : "dialog"} aria-label={title} data-testid="chat-panel">
          <header className={s.header}>
            {fullPage && <span className={s.brandMark} aria-hidden="true">G</span>}
            <span className={s.titleWrap}>
              <span className={s.title}>{title}</span>
              
            </span>
            {fullPage && onSignOut && <button type="button" className={s.iconBtn} onClick={onSignOut} data-testid="sign-out" title="Sign out">Sign out</button>}
            <button type="button" className={s.iconBtn} onClick={() => void newChat()} data-testid="new-chat" title="Start a new chat">{fullPage ? "+ New chat" : "New"}</button>
            {!fullPage && <button type="button" className={s.iconBtn} onClick={toggle} aria-label="Close chat"><CloseIcon size={16} /></button>}
          </header>

          {showTokenMeter && <TokenMeter totals={totals} />}
          <div className={s.body} role="log" aria-live="polite" aria-relevant="additions text" onScroll={fullPage ? onScroll : undefined}>
            {messages.length === 0 ? (
              <div className={fullPage ? s.hero : s.welcome} data-testid="welcome">
                {fullPage ? (
                  <>
                    <h1 className={s.heroTitle}>Hi, I'm Grokie</h1>
                    <p className={s.heroSub}>What do you want to build today? Ask about sensors, kits, wiring and block code, or tell me a project idea and I'll guide you through it step by step.</p>
                  </>
                ) : (
                  "Hi! I'm Grokie. Ask me about sensors, kits, wiring, block code and applications."
                )}
                <div className={fullPage ? s.cards : s.suggestions}>
                  {suggestions.map((q) => (
                    <button key={q} type="button" className={fullPage ? s.card : s.chip} onClick={() => void send(q)}>
                      <span>{q}</span>{fullPage && <i aria-hidden="true">→</i>}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((m) => <MessageBubble key={m.id} msg={m} onRate={rate} showTokens={showTokenMeter} baseUrl={cfg.baseUrl} />)
            )}
            <div ref={endRef} />
          </div>

          {error && (
            <div className={s.notice} role="alert" data-testid="chat-error">
              <span>{error}</span>
              <button type="button" className={s.link} onClick={clearError}>Dismiss</button>
            </div>
          )}
          {fullPage && showJump && messages.length > 0 && (
            <button type="button" className={s.jump} onClick={() => endRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" })} aria-label="Jump to the latest message" data-testid="jump">↓</button>
          )}
          <Composer busy={busy} onSend={(t) => void send(t)} onStop={stop} focusSignal={focusSignal} />
          {fullPage && <p className={s.disclaimer}>{title} can make mistakes. Check important things with your teacher. Enter to send · Shift+Enter for a new line.</p>}
        </section>
      )}
      {!fullPage && <button type="button" className={s.launcher} onClick={toggle} aria-label={open ? "Close Grokie" : "Open Grokie"}
        aria-expanded={open} data-testid="launcher">{open ? <CloseIcon /> : <ChatIcon />}</button>}
    </div>
  );
}
