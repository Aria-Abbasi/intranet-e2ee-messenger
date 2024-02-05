"""Time-limited, single-use cryptographic invite links."""

from __future__ import annotations

import hashlib
import secrets
import time

from .db import Database


class InviteError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class InviteService:
    def __init__(self, db: Database, clock=time.time) -> None:
        self.db = db
        self.clock = clock

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create(self, conversation_id: str, created_by: str, ttl_seconds: int, max_uses: int) -> dict[str, object]:
        now = self.clock()
        token = secrets.token_urlsafe(32)
        self.db.execute(
            "INSERT INTO invites (token_hash, conversation_id, created_by, created_at, expires_at, max_uses, uses)"
            " VALUES (?, ?, ?, ?, ?, ?, 0)",
            (self._hash(token), conversation_id, created_by, now, now + ttl_seconds, max_uses),
        )
        return {
            "token": token,
            "conversation_id": conversation_id,
            "expires_at": now + ttl_seconds,
            "max_uses": max_uses,
        }

    def accept(self, token: str, user_id: str) -> dict[str, object]:
        record = self.db.fetch_one("SELECT * FROM invites WHERE token_hash = ?", (self._hash(token),))
        if record is None:
            raise InviteError("invite_not_found", "invite link is invalid")
        now = self.clock()
        if record["expires_at"] <= now:
            raise InviteError("invite_expired", "invite link has expired")
        if record["uses"] >= record["max_uses"]:
            raise InviteError("invite_exhausted", "invite link has already been used")
        self.db.execute("UPDATE invites SET uses = uses + 1 WHERE token_hash = ?", (record["token_hash"],))
        self.db.execute(
            "INSERT OR IGNORE INTO members (conversation_id, user_id, joined_at) VALUES (?, ?, ?)",
            (record["conversation_id"], user_id, now),
        )
        return {"conversation_id": record["conversation_id"], "uses": record["uses"] + 1}
