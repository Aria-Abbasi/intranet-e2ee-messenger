"""Resumable 256 KiB chunked uploads."""

from __future__ import annotations

import hashlib

import pytest

CHUNK = 256 * 1024


@pytest.fixture
def payload() -> bytes:
    return bytes((index * 31) % 256 for index in range(CHUNK * 2 + 1234))


@pytest.fixture
def upload(client, conversation, payload):
    response = client.post(
        "/api/uploads",
        json={
            "conversation_id": conversation["id"],
            "filename": "voice-note.bin",
            "size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        },
    )
    assert response.status_code == 201
    return response.json()


def test_out_of_order_chunks_assemble(client, upload, payload) -> None:
    upload_id = upload["upload_id"]
    assert upload["total_chunks"] == 3
    for index in (2, 0, 1):
        chunk = payload[index * CHUNK : (index + 1) * CHUNK]
        response = client.put(f"/api/uploads/{upload_id}/chunks/{index}", content=chunk)
        assert response.status_code == 200
    status = client.get(f"/api/uploads/{upload_id}").json()
    assert status["missing"] == []
    completed = client.post(f"/api/uploads/{upload_id}/complete")
    assert completed.status_code == 200
    assert completed.json()["sha256"] == hashlib.sha256(payload).hexdigest()
    download = client.get(f"/api/files/{upload_id}")
    assert download.status_code == 200
    assert download.content == payload


def test_complete_is_idempotent(client, upload, payload) -> None:
    upload_id = upload["upload_id"]
    for index in range(3):
        client.put(
            f"/api/uploads/{upload_id}/chunks/{index}",
            content=payload[index * CHUNK : (index + 1) * CHUNK],
        )
    first = client.post(f"/api/uploads/{upload_id}/complete")
    second = client.post(f"/api/uploads/{upload_id}/complete")
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["already_complete"] is True


def test_status_reports_missing_chunks_for_resume(client, upload, payload) -> None:
    upload_id = upload["upload_id"]
    client.put(f"/api/uploads/{upload_id}/chunks/0", content=payload[:CHUNK])
    status = client.get(f"/api/uploads/{upload_id}").json()
    assert status["received"] == [0]
    assert status["missing"] == [1, 2]
    assert status["completed"] is False


def test_complete_before_all_chunks_is_rejected(client, upload, payload) -> None:
    upload_id = upload["upload_id"]
    client.put(f"/api/uploads/{upload_id}/chunks/0", content=payload[:CHUNK])
    response = client.post(f"/api/uploads/{upload_id}/complete")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "incomplete"


def test_checksum_mismatch_resets_upload(client, conversation, payload) -> None:
    response = client.post(
        "/api/uploads",
        json={
            "conversation_id": conversation["id"],
            "filename": "tampered.bin",
            "size": len(payload),
            "sha256": "0" * 64,
        },
    )
    upload_id = response.json()["upload_id"]
    for index in range(3):
        client.put(
            f"/api/uploads/{upload_id}/chunks/{index}",
            content=payload[index * CHUNK : (index + 1) * CHUNK],
        )
    completed = client.post(f"/api/uploads/{upload_id}/complete")
    assert completed.status_code == 422
    assert completed.json()["detail"]["code"] == "checksum_mismatch"
    status = client.get(f"/api/uploads/{upload_id}").json()
    assert status["received"] == []


def test_size_mismatch_can_be_retried_without_500(client, conversation) -> None:
    payload = b"0123456789a"
    response = client.post(
        "/api/uploads",
        json={
            "conversation_id": conversation["id"],
            "filename": "wrong-size.bin",
            "size": 10,
            "sha256": hashlib.sha256(payload).hexdigest(),
        },
    )
    upload_id = response.json()["upload_id"]
    client.put(f"/api/uploads/{upload_id}/chunks/0", content=payload)
    first = client.post(f"/api/uploads/{upload_id}/complete")
    assert first.status_code == 422
    assert first.json()["detail"]["code"] == "size_mismatch"
    second = client.post(f"/api/uploads/{upload_id}/complete")
    assert second.status_code == 422
    assert second.json()["detail"]["code"] == "incomplete"
    assert client.get(f"/api/uploads/{upload_id}").json()["received"] == []


def test_chunk_index_out_of_range(client, upload) -> None:
    response = client.put(f"/api/uploads/{upload['upload_id']}/chunks/9", content=b"x")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_chunk"


def test_unknown_upload_is_404(client) -> None:
    assert client.get("/api/uploads/u_missing").status_code == 404
