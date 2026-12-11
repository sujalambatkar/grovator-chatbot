# Adding the chat bubble to the Grovator learning section

**Goal:** a signed-in student sees a bubble in the corner of the learning section. Clicking it opens a small chat window.
Students do not log in a second time.

```
student's browser ──(1) ask for a chat token──▶ Grovator server (knows who is signed in)
        │         ◀──────── token ───────────┘
        └──(2) questions + token──▶ chatbot server ──▶ answers
```

## 1. Grovator server: give the signed-in student a token

Add one endpoint, for example `GET /api/chat-token`, that works only for a signed-in student and returns a signed JWT:

| Claim | Value |
|---|---|
| `sub` | the student's ID. **Different for every student.** Prefer an internal ID, not an e-mail or name |
| `org_id` | the student's school or organisation ID (use one fixed value if there are none) |
| `exp` | expiry time, for example 1 hour from now |

All three are required. Sign with **HS256** and a shared secret of at least 32 characters. The secret stays on the two
servers and never goes into browser code.

```js
// Node example (jsonwebtoken). Adapt to your stack.
app.get("/api/chat-token", requireSignedInStudent, (req, res) => {
  const token = jwt.sign({ sub: String(req.user.id), org_id: String(req.user.schoolId) },
                         process.env.CHATBOT_JWT_SECRET, { algorithm: "HS256", expiresIn: "1h" });
  res.json({ token });
});
```

## 2. Learning section: add the bubble

The bubble is a React component. For a Next.js site, copy `frontend/src/components/chat`, `frontend/src/lib` and
`frontend/src/hooks` from the chatbot repository (the files import each other through the `@/` path alias).

```tsx
"use client";
import { useCallback } from "react";
import { ChatWidget } from "@/components/chat";

export function StudentChat({ studentId }: { studentId: string }) {
  const getToken = useCallback(async () => {
    const res = await fetch("/api/chat-token", { credentials: "include" });
    return res.ok ? (await res.json()).token : null;
  }, []);

  return (
    <ChatWidget
      apiUrl="https://CHATBOT-SERVER-ADDRESS"
      getToken={getToken}
      storageKey={studentId}   // keeps each student's conversation separate in the tab
      suggestions={["How do I connect the buzzer?", "Which sensors can I use for a smart home?"]}
      onAuthError={() => { window.location.href = "/login"; }}
    />
  );
}
```

* Do **not** set `fullPage`: without it the widget is the corner bubble.
* Pass your own `suggestions`. The built-in starter questions are out of date.
* `getToken` runs before every message. If the endpoint is slow, keep the token in memory until shortly before it expires.
* Render the component only on learning-section pages, and only for signed-in students.

## 3. Chatbot server settings (`backend/.env`)

```
ENVIRONMENT=production
JWT_SECRET=<the same secret as on the Grovator server>
JWT_ALGORITHM=HS256
CORS_ORIGINS=https://<address of the learning site>   # exact origin, no trailing slash
DEMO_MODE=false
LOGIN_EMAIL=                                          # empty: no separate chatbot login
LOGIN_PASSWORD=
```

Serve the chatbot over HTTPS. For capacity settings see "Running for many students" in the [README](../../README.md).

## 4. Questions for Grovator's developers

1. What is the learning section built with? If it is not React or Next.js, the bubble needs a separate script-tag build,
   which does not exist yet.
2. How does sign-in work, and can your server issue the token above?
3. Who will host the chatbot server, and at what address?

## 5. Check that it works

1. Sign in as a student: the bubble appears and a question gets an answer.
2. Sign out: the bubble is gone, and calling the chatbot without a token returns HTTP 401.
3. Sign in as a second student in the same browser: the first student's conversation is not shown.

This has not been tried against the real Grovator platform. The token format is the chatbot's assumption.
