"""Request and response models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

KINDS = Literal["text", "file", "voice", "call-signal"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserIn(StrictModel):
    username: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$")
    public_key: str = Field(min_length=16, max_length=512)


class ConversationIn(StrictModel):
    title: str = Field(min_length=1, max_length=120)
    members: list[UserIn] = Field(min_length=1, max_length=32)


class MessageIn(StrictModel):
    conversation_id: str
    ciphertext: str = Field(min_length=1, max_length=4_000_000)
    iv: str = Field(min_length=8, max_length=64)
    kind: KINDS = "text"
    reply_to: str | None = None
    ttl_seconds: int | None = Field(default=None, ge=1, le=604_800)


class ReactionIn(StrictModel):
    message_id: str
    emoji: str = Field(min_length=1, max_length=8)


class ReceiptIn(StrictModel):
    message_id: str


class InviteIn(StrictModel):
    conversation_id: str
    ttl_seconds: int = Field(default=3600, ge=60, le=604_800)
    max_uses: int = Field(default=1, ge=1, le=100)


class InviteAccept(StrictModel):
    token: str = Field(min_length=16, max_length=256)
    user: UserIn


class UploadIn(StrictModel):
    conversation_id: str
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(ge=1, le=1_073_741_824)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ChunkStatus(StrictModel):
    upload_id: str
    received: list[int]
    missing: list[int]
    total_chunks: int
    completed: bool


class MessageOut(StrictModel):
    id: str
    conversation_id: str
    sender_id: str
    ciphertext: str
    iv: str
    kind: str
    reply_to: str | None
    created_at: float
    expires_at: float | None

    @field_validator("kind")
    @classmethod
    def _known_kind(cls, value: str) -> str:
        if value not in {"text", "file", "voice", "call-signal"}:
            raise ValueError("unknown message kind")
        return value
