"""In-memory WebSocket hub: presence, typing, receipts, reactions, call signaling."""

from __future__ import annotations

import json
import time
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

from .db import Database


class Hub:
    def __init__(self, db: Database, clock=time.time) -> None:
        self.db = db
        self.clock = clock
        self._rooms: dict[str, set[WebSocket]] = defaultdict(set)
        self._sessions: dict[WebSocket, dict[str, Any]] = {}
        self._typing: dict[str, dict[str, float]] = defaultdict(dict)

    def session(self, websocket: WebSocket) -> dict[str, Any] | None:
        return self._sessions.get(websocket)

    def join(self, websocket: WebSocket, conversation_id: str, user_id: str, username: str) -> None:
        self._rooms[conversation_id].add(websocket)
        self._sessions[websocket] = {
            "user_id": user_id,
            "username": username,
            "conversation_id": conversation_id,
        }

    def leave(self, websocket: WebSocket) -> dict[str, Any] | None:
        session = self._sessions.pop(websocket, None)
        if session is None:
            return None
        room = self._rooms.get(session["conversation_id"])
        if room is not None:
            room.discard(websocket)
            if not room:
                self._rooms.pop(session["conversation_id"], None)
        self._typing.get(session["conversation_id"], {}).pop(session["username"], None)
        return session

    def presence(self, conversation_id: str) -> list[str]:
        names = []
        for websocket in self._rooms.get(conversation_id, set()):
            session = self._sessions.get(websocket)
            if session is not None:
                names.append(session["username"])
        return sorted(set(names))

    def active_typing(self, conversation_id: str) -> list[str]:
        now = self.clock()
        entries = self._typing.get(conversation_id, {})
        for name, expiry in list(entries.items()):
            if expiry <= now:
                entries.pop(name, None)
        return sorted(entries)

    def mark_typing(self, conversation_id: str, username: str, seconds: float = 3.0) -> None:
        self._typing[conversation_id][username] = self.clock() + seconds

    async def broadcast(self, conversation_id: str, payload: dict[str, Any], exclude: WebSocket | None = None) -> None:
        message = json.dumps(payload)
        dead: list[WebSocket] = []
        for websocket in list(self._rooms.get(conversation_id, set())):
            if websocket is exclude:
                continue
            try:
                await websocket.send_text(message)
            except RuntimeError:
                dead.append(websocket)
        for websocket in dead:
            self.leave(websocket)

    async def send(self, websocket: WebSocket, payload: dict[str, Any]) -> None:
        await websocket.send_text(json.dumps(payload))
