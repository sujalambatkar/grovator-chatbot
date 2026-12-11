"""What the route handlers of the chat pipeline share about one message."""
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.chat.appkb import Entities
from app.core.auth import Principal
from app.memory.session import SessionState

Event = dict[str, Any]
Events = AsyncIterator[Event]


@dataclass
class Request:
    p: Principal
    sid: str
    state: SessionState
    message: str                      # cleaned, resolved: what is being answered
    base: dict[str, Any]
    mentioned: list[str] = field(default_factory=list)    # gateway devices named in the message
    ents: Entities = field(default_factory=Entities)      # sensors / blocks / kits named (or carried over)
    recent: Entities = field(default_factory=Entities)    # the same, from the last turns
    faq_note: str = ""                # nearest FAQ entries, sent to the model as notes
    app_ctx: bool = False             # the chat is about an installed application
    had_history: bool = False
