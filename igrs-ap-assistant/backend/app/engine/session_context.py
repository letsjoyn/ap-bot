"""Thread-safe bounded in-memory calculation slot store for multi-turn follow-ups."""
from __future__ import annotations

from collections import OrderedDict
from threading import Lock
from typing import Any, Optional

_MAX_SESSIONS = 500
_LOCK = Lock()
_SESSIONS: OrderedDict[str, dict[str, Any]] = OrderedDict()


def get_session_slots(session_id: Optional[str]) -> Optional[dict[str, Any]]:
    """Return a shallow copy of stored calculation slots for session_id, if present."""
    if not session_id or not session_id.strip():
        return None
    key = session_id.strip()
    with _LOCK:
        data = _SESSIONS.get(key)
        if data is None:
            return None
        _SESSIONS.move_to_end(key)
        return dict(data)


def save_session_slots(session_id: Optional[str], slots: dict[str, Any]) -> None:
    """Persist resolved calculation slots for session_id (LRU bounded)."""
    if not session_id or not session_id.strip():
        return
    key = session_id.strip()
    with _LOCK:
        _SESSIONS[key] = dict(slots)
        _SESSIONS.move_to_end(key)
        while len(_SESSIONS) > _MAX_SESSIONS:
            _SESSIONS.popitem(last=False)


def clear_session_slots(session_id: Optional[str]) -> bool:
    """Remove stored calculation slots for session_id; return True if cleared."""
    if not session_id or not session_id.strip():
        return False
    key = session_id.strip()
    with _LOCK:
        return _SESSIONS.pop(key, None) is not None
