"""FastAPI application: REST history, resumable uploads, and the WebSocket hub."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from .chunks import ChunkError, ChunkStore
from .db import Database
from .hub import Hub
from .invites import InviteError, InviteService
from .schemas import (
    ConversationIn,
    InviteAccept,
    InviteIn,
    MessageIn,
    ReactionIn,
    ReceiptIn,
    UploadIn,
    UserIn,
)

MAX_MESSAGE_BYTES = 4_000_000
logger = logging.getLogger("intranet-e2ee-messenger")


def _upsert_user(db: Database, user: UserIn, now: float) -> str:
    existing = db.fetch_one("SELECT * FROM users WHERE username = ?", (user.username,))
    if existing is not None:
        if existing["public_key"] != user.public_key:
            raise HTTPException(status_code=409, detail="username is already registered with another key")
        return existing["id"]
    user_id = "u_" + secrets.token_hex(8)
    db.execute(
        "INSERT INTO users (id, username, public_key, created_at) VALUES (?, ?, ?, ?)",
        (user_id, user.username, user.public_key, now),
    )
    return user_id


def create_app(
    database_path: str | Path | None = None,
    upload_root: str | Path | None = None,
    clock=time.time,
) -> FastAPI:
    db_path = database_path or "messenger.db"
    db = Database(db_path)
    store = ChunkStore(db, upload_root or Path(db_path).parent / "uploads", clock=clock)
    invites = InviteService(db, clock=clock)
    hub = Hub(db, clock=clock)

    app = FastAPI(title="intranet-e2ee-messenger", version="0.1.0")
    app.state.db = db
    app.state.store = store
    app.state.invites = invites
    app.state.hub = hub
    app.state.started_at = time.time()

    async def sweeper() -> None:
        while True:
            await asyncio.sleep(5)
            with contextlib.suppress(Exception):
                db.sweep_expired()

    @app.on_event("startup")
    async def _startup() -> None:
        app.state.sweeper = asyncio.create_task(sweeper())

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        task = getattr(app.state, "sweeper", None)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "uptime_seconds": round(time.time() - app.state.started_at, 2),
            "conversations": len(db.fetch_all("SELECT id FROM conversations")),
            "messages": len(db.fetch_all("SELECT id FROM messages")),
        }

    @app.post("/api/conversations", status_code=201)
    async def create_conversation(payload: ConversationIn) -> dict[str, Any]:
        now = clock()
        resolved = []
        for user in payload.members:
            resolved.append((_upsert_user(db, user, now), user.username, user.public_key))
        conversation_id = "c_" + secrets.token_hex(8)
        with db.connect() as connection:
            connection.execute(
                "INSERT INTO conversations (id, title, created_at) VALUES (?, ?, ?)",
                (conversation_id, payload.title, now),
            )
            for user_id, _, _ in resolved:
                connection.execute(
                    "INSERT OR IGNORE INTO members (conversation_id, user_id, joined_at) VALUES (?, ?, ?)",
                    (conversation_id, user_id, now),
                )
        members = [
            {"id": user_id, "username": username, "public_key": key}
            for user_id, username, key in resolved
        ]
        return {"id": conversation_id, "title": payload.title, "members": members, "created_at": now}

    @app.get("/api/conversations")
    async def list_conversations(user_id: str | None = None) -> dict[str, Any]:
        if user_id:
            rows = db.fetch_all(
                "SELECT c.* FROM conversations c JOIN members m ON m.conversation_id = c.id"
                " WHERE m.user_id = ? ORDER BY c.created_at",
                (user_id,),
            )
        else:
            rows = db.fetch_all("SELECT * FROM conversations ORDER BY created_at")
        return {"items": rows}

    @app.get("/api/conversations/{conversation_id}/members")
    async def members(conversation_id: str) -> dict[str, Any]:
        rows = db.fetch_all(
            "SELECT u.id, u.username, u.public_key FROM users u JOIN members m ON m.user_id = u.id"
            " WHERE m.conversation_id = ?",
            (conversation_id,),
        )
        return {"items": rows}

    @app.get("/api/conversations/{conversation_id}/messages")
    async def messages(
        conversation_id: str,
        limit: int = 100,
        before: float | None = None,
        before_id: str | None = None,
    ) -> dict[str, Any]:
        limit = max(1, min(limit, 500))
        if before is None:
            rows = db.fetch_all(
                "SELECT * FROM messages WHERE conversation_id = ?"
                " ORDER BY created_at DESC, id DESC LIMIT ?",
                (conversation_id, limit),
            )
        elif before_id is None:
            rows = db.fetch_all(
                "SELECT * FROM messages WHERE conversation_id = ? AND created_at < ?"
                " ORDER BY created_at DESC, id DESC LIMIT ?",
                (conversation_id, before, limit),
            )
        else:
            rows = db.fetch_all(
                "SELECT * FROM messages WHERE conversation_id = ?"
                " AND (created_at < ? OR (created_at = ? AND id < ?))"
                " ORDER BY created_at DESC, id DESC LIMIT ?",
                (conversation_id, before, before, before_id, limit),
            )
        return {"items": list(reversed(rows))}

    @app.post("/api/messages", status_code=201)
    async def post_message(payload: MessageIn) -> dict[str, Any]:
        if len(payload.ciphertext.encode("utf-8")) > MAX_MESSAGE_BYTES:
            raise HTTPException(status_code=413, detail="ciphertext too large")
        conversation = db.fetch_one("SELECT id FROM conversations WHERE id = ?", (payload.conversation_id,))
        if conversation is None:
            raise HTTPException(status_code=404, detail="conversation not found")
        now = clock()
        message_id = "m_" + secrets.token_hex(8)
        expires_at = now + payload.ttl_seconds if payload.ttl_seconds else None
        db.execute(
            "INSERT INTO messages (id, conversation_id, sender_id, ciphertext, iv, kind, reply_to, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                message_id,
                payload.conversation_id,
                "rest",
                payload.ciphertext,
                payload.iv,
                payload.kind,
                payload.reply_to,
                now,
                expires_at,
            ),
        )
        return {"id": message_id, "created_at": now, "expires_at": expires_at}

    @app.post("/api/reactions", status_code=201)
    async def react(payload: ReactionIn) -> dict[str, Any]:
        if db.fetch_one("SELECT id FROM messages WHERE id = ?", (payload.message_id,)) is None:
            raise HTTPException(status_code=404, detail="message not found")
        now = clock()
        db.execute(
            "INSERT OR IGNORE INTO reactions (message_id, user_id, emoji, created_at) VALUES (?, ?, ?, ?)",
            (payload.message_id, "rest", payload.emoji, now),
        )
        return {"message_id": payload.message_id, "emoji": payload.emoji}

    @app.post("/api/receipts", status_code=201)
    async def receipt(payload: ReceiptIn) -> dict[str, Any]:
        if db.fetch_one("SELECT id FROM messages WHERE id = ?", (payload.message_id,)) is None:
            raise HTTPException(status_code=404, detail="message not found")
        now = clock()
        db.execute(
            "INSERT OR REPLACE INTO receipts (message_id, user_id, read_at) VALUES (?, ?, ?)",
            (payload.message_id, "rest", now),
        )
        return {"message_id": payload.message_id, "read_at": now}

    @app.post("/api/invites", status_code=201)
    async def create_invite(payload: InviteIn) -> dict[str, Any]:
        conversation = db.fetch_one("SELECT id FROM conversations WHERE id = ?", (payload.conversation_id,))
        if conversation is None:
            raise HTTPException(status_code=404, detail="conversation not found")
        return invites.create(payload.conversation_id, "rest", payload.ttl_seconds, payload.max_uses)

    @app.post("/api/invites/accept")
    async def accept_invite(payload: InviteAccept) -> dict[str, Any]:
        now = clock()
        user_id = _upsert_user(db, payload.user, now)
        try:
            result = invites.accept(payload.token, user_id)
        except InviteError as exc:
            status = 410 if exc.code in {"invite_expired", "invite_exhausted"} else 404
            raise HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message}) from exc
        conversation = db.fetch_one("SELECT * FROM conversations WHERE id = ?", (result["conversation_id"],))
        return {"conversation": conversation, "user_id": user_id, "uses": result["uses"]}

    @app.post("/api/uploads", status_code=201)
    async def create_upload(payload: UploadIn) -> dict[str, Any]:
        if db.fetch_one("SELECT id FROM conversations WHERE id = ?", (payload.conversation_id,)) is None:
            raise HTTPException(status_code=404, detail="conversation not found")
        try:
            return store.create(payload.conversation_id, payload.filename, payload.size, payload.sha256)
        except ChunkError as exc:
            raise HTTPException(status_code=413, detail={"code": exc.code, "message": exc.message}) from exc

    @app.put("/api/uploads/{upload_id}/chunks/{index}")
    async def put_chunk(upload_id: str, index: int, request: Request) -> dict[str, Any]:
        data = await request.body()
        try:
            return store.put(upload_id, index, data)
        except ChunkError as exc:
            status = 404 if exc.code == "upload_not_found" else 422
            raise HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message}) from exc

    @app.get("/api/uploads/{upload_id}")
    async def upload_status(upload_id: str) -> dict[str, Any]:
        try:
            return store.status(upload_id)
        except ChunkError as exc:
            raise HTTPException(status_code=404, detail={"code": exc.code, "message": exc.message}) from exc

    @app.post("/api/uploads/{upload_id}/complete")
    async def complete_upload(upload_id: str) -> dict[str, Any]:
        try:
            return store.complete(upload_id)
        except ChunkError as exc:
            status = 404 if exc.code == "upload_not_found" else 422
            raise HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message}) from exc

    @app.get("/api/files/{upload_id}")
    async def download(upload_id: str) -> FileResponse:
        try:
            path = store.path_for(upload_id)
            metadata = store.metadata(upload_id)
        except ChunkError as exc:
            raise HTTPException(status_code=404, detail={"code": exc.code, "message": exc.message}) from exc
        return FileResponse(path, filename=str(metadata["filename"]), media_type="application/octet-stream")

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            hello = await websocket.receive_json()
            if hello.get("type") != "hello":
                await websocket.close(code=1008, reason="hello required")
                return
            user = UserIn(username=hello.get("username", ""), public_key=hello.get("public_key", ""))
            conversation_id = str(hello.get("conversation_id", ""))
            conversation = db.fetch_one("SELECT id FROM conversations WHERE id = ?", (conversation_id,))
            if conversation is None:
                await websocket.close(code=1008, reason="conversation not found")
                return
            user_id = _upsert_user(db, user, clock())
            db.execute(
                "INSERT OR IGNORE INTO members (conversation_id, user_id, joined_at) VALUES (?, ?, ?)",
                (conversation_id, user_id, clock()),
            )
            hub.join(websocket, conversation_id, user_id, user.username)
            await hub.send(
                websocket,
                {
                    "type": "welcome",
                    "user_id": user_id,
                    "conversation_id": conversation_id,
                    "presence": hub.presence(conversation_id),
                },
            )
            await hub.broadcast(
                conversation_id,
                {"type": "presence", "users": hub.presence(conversation_id)},
            )
            while True:
                payload = await websocket.receive_json()
                kind = payload.get("type")
                if kind == "message":
                    body = MessageIn(
                        conversation_id=conversation_id,
                        ciphertext=payload.get("ciphertext", ""),
                        iv=payload.get("iv", ""),
                        kind=payload.get("kind", "text"),
                        reply_to=payload.get("reply_to"),
                        ttl_seconds=payload.get("ttl_seconds"),
                    )
                    now = clock()
                    message_id = "m_" + secrets.token_hex(8)
                    expires_at = now + body.ttl_seconds if body.ttl_seconds else None
                    db.execute(
                        "INSERT INTO messages (id, conversation_id, sender_id, ciphertext, iv, kind, reply_to, created_at, expires_at)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            message_id,
                            conversation_id,
                            user_id,
                            body.ciphertext,
                            body.iv,
                            body.kind,
                            body.reply_to,
                            now,
                            expires_at,
                        ),
                    )
                    await hub.broadcast(
                        conversation_id,
                        {
                            "type": "message",
                            "id": message_id,
                            "conversation_id": conversation_id,
                            "sender_id": user_id,
                            "sender": user.username,
                            "ciphertext": body.ciphertext,
                            "iv": body.iv,
                            "kind": body.kind,
                            "reply_to": body.reply_to,
                            "created_at": now,
                            "expires_at": expires_at,
                        },
                        exclude=websocket,
                    )
                elif kind == "typing":
                    hub.mark_typing(conversation_id, user.username)
                    await hub.broadcast(
                        conversation_id,
                        {"type": "typing", "users": hub.active_typing(conversation_id)},
                        exclude=websocket,
                    )
                elif kind == "read":
                    message_id = str(payload.get("message_id", ""))
                    if db.fetch_one("SELECT id FROM messages WHERE id = ?", (message_id,)) is None:
                        await hub.send(
                            websocket,
                            {"type": "error", "code": "message_not_found", "message": "message not found"},
                        )
                        continue
                    db.execute(
                        "INSERT OR REPLACE INTO receipts (message_id, user_id, read_at) VALUES (?, ?, ?)",
                        (message_id, user_id, clock()),
                    )
                    await hub.broadcast(
                        conversation_id,
                        {"type": "read", "message_id": payload.get("message_id"), "user": user.username},
                        exclude=websocket,
                    )
                elif kind == "reaction":
                    message_id = str(payload.get("message_id", ""))
                    if db.fetch_one("SELECT id FROM messages WHERE id = ?", (message_id,)) is None:
                        await hub.send(
                            websocket,
                            {"type": "error", "code": "message_not_found", "message": "message not found"},
                        )
                        continue
                    db.execute(
                        "INSERT OR IGNORE INTO reactions (message_id, user_id, emoji, created_at) VALUES (?, ?, ?, ?)",
                        (message_id, user_id, payload.get("emoji", ""), clock()),
                    )
                    await hub.broadcast(
                        conversation_id,
                        {
                            "type": "reaction",
                            "message_id": payload.get("message_id"),
                            "emoji": payload.get("emoji"),
                            "user": user.username,
                        },
                        exclude=websocket,
                    )
                elif kind == "signal":
                    await hub.broadcast(
                        conversation_id,
                        {"type": "signal", "from": user.username, "payload": payload.get("payload")},
                        exclude=websocket,
                    )
        except WebSocketDisconnect:
            logger.debug("websocket client disconnected")
        except Exception as exc:  # noqa: BLE001 - surface protocol errors to the client
            with contextlib.suppress(Exception):
                await websocket.send_json({"type": "error", "message": str(exc)})
        finally:
            session = hub.leave(websocket)
            if session is not None:
                with contextlib.suppress(Exception):
                    await hub.broadcast(
                        session["conversation_id"],
                        {"type": "presence", "users": hub.presence(session["conversation_id"])},
                    )

    return app
