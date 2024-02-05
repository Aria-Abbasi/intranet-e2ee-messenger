"""Resumable 256 KiB chunked encrypted uploads."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from pathlib import Path

from .db import Database

CHUNK_SIZE = 256 * 1024
MAX_TOTAL_BYTES = 1_073_741_824


class ChunkError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ChunkStore:
    def __init__(self, db: Database, root: str | Path = "var/uploads", clock=time.time) -> None:
        self.db = db
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.clock = clock

    def create(self, conversation_id: str, filename: str, size: int, sha256: str) -> dict[str, object]:
        if size > MAX_TOTAL_BYTES:
            raise ChunkError("too_large", "upload exceeds the maximum size")
        upload_id = secrets.token_hex(12)
        total = (size + CHUNK_SIZE - 1) // CHUNK_SIZE
        (self.root / upload_id).mkdir(parents=True, exist_ok=True)
        self.db.execute(
            "INSERT INTO uploads (id, conversation_id, filename, size, sha256, chunk_size, total_chunks, received, completed, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, '[]', 0, ?)",
            (upload_id, conversation_id, filename, size, sha256, CHUNK_SIZE, total, self.clock()),
        )
        return {"upload_id": upload_id, "chunk_size": CHUNK_SIZE, "total_chunks": total}

    def _record(self, upload_id: str) -> dict:
        record = self.db.fetch_one("SELECT * FROM uploads WHERE id = ?", (upload_id,))
        if record is None:
            raise ChunkError("upload_not_found", "upload does not exist")
        return record

    def put(self, upload_id: str, index: int, data: bytes) -> dict[str, object]:
        record = self._record(upload_id)
        total = int(record["total_chunks"])
        if index < 0 or index >= total:
            raise ChunkError("invalid_chunk", "chunk index is out of range")
        expected = CHUNK_SIZE
        if index == total - 1:
            expected = int(record["size"]) - CHUNK_SIZE * (total - 1)
        if len(data) > CHUNK_SIZE:
            raise ChunkError("chunk_too_large", "chunk exceeds the 256 KiB limit")
        if len(data) == 0:
            raise ChunkError("empty_chunk", "chunk must not be empty")
        if len(data) != expected and index != total - 1:
            raise ChunkError("invalid_chunk_size", "chunk size does not match the upload plan")
        (self.root / upload_id / f"{index:06d}.part").write_bytes(data)
        received = set(json.loads(record["received"]))
        received.add(index)
        self.db.execute(
            "UPDATE uploads SET received = ? WHERE id = ?",
            (json.dumps(sorted(received)), upload_id),
        )
        return {"upload_id": upload_id, "received": len(received), "total": total}

    def status(self, upload_id: str) -> dict[str, object]:
        record = self._record(upload_id)
        received = json.loads(record["received"])
        total = int(record["total_chunks"])
        return {
            "upload_id": upload_id,
            "received": received,
            "missing": [index for index in range(total) if index not in received],
            "total_chunks": total,
            "completed": bool(record["completed"]),
        }

    def complete(self, upload_id: str) -> dict[str, object]:
        record = self._record(upload_id)
        if record["completed"]:
            return {
                "upload_id": upload_id,
                "size": record["size"],
                "sha256": record["sha256"],
                "already_complete": True,
            }
        status = self.status(upload_id)
        if status["missing"]:
            raise ChunkError("incomplete", f"missing chunks: {status['missing']}")
        digest = hashlib.sha256()
        assembled = self.root / upload_id / "assembled.bin"
        with assembled.open("wb") as target:
            for index in range(int(record["total_chunks"])):
                target.write((self.root / upload_id / f"{index:06d}.part").read_bytes())
        for index in range(int(record["total_chunks"])):
            (self.root / upload_id / f"{index:06d}.part").unlink()
        data = assembled.read_bytes()
        digest.update(data)
        if digest.hexdigest() != record["sha256"]:
            assembled.unlink()
            self.db.execute("UPDATE uploads SET received = '[]' WHERE id = ?", (upload_id,))
            raise ChunkError("checksum_mismatch", "assembled file hash does not match")
        if len(data) != int(record["size"]):
            assembled.unlink()
            self.db.execute("UPDATE uploads SET received = '[]' WHERE id = ?", (upload_id,))
            raise ChunkError("size_mismatch", "assembled file size does not match")
        self.db.execute("UPDATE uploads SET completed = 1 WHERE id = ?", (upload_id,))
        return {"upload_id": upload_id, "size": len(data), "sha256": digest.hexdigest()}

    def path_for(self, upload_id: str) -> Path:
        record = self._record(upload_id)
        if not record["completed"]:
            raise ChunkError("not_completed", "upload is not complete")
        return self.root / upload_id / "assembled.bin"

    def metadata(self, upload_id: str) -> dict[str, object]:
        record = self._record(upload_id)
        return {
            "upload_id": upload_id,
            "filename": record["filename"],
            "size": record["size"],
            "sha256": record["sha256"],
            "conversation_id": record["conversation_id"],
        }
