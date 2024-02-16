"""Time-limited, single-use invite links."""

from __future__ import annotations


def _invite(client, conversation, ttl=3600, max_uses=1):
    return client.post(
        "/api/invites",
        json={"conversation_id": conversation["id"], "ttl_seconds": ttl, "max_uses": max_uses},
    )


def test_accept_invite_joins_conversation(client, conversation) -> None:
    token = _invite(client, conversation).json()["token"]
    response = client.post(
        "/api/invites/accept",
        json={"token": token, "user": {"username": "linus", "public_key": "D" * 44}},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["conversation"]["id"] == conversation["id"]
    members = client.get(f"/api/conversations/{conversation['id']}/members").json()["items"]
    assert "linus" in {member["username"] for member in members}


def test_expired_invite_is_rejected(client, conversation, clock) -> None:
    token = _invite(client, conversation, ttl=60).json()["token"]
    clock.advance(61)
    response = client.post(
        "/api/invites/accept",
        json={"token": token, "user": {"username": "linus", "public_key": "D" * 44}},
    )
    assert response.status_code == 410
    assert response.json()["detail"]["code"] == "invite_expired"


def test_single_use_invite_cannot_be_replayed(client, conversation) -> None:
    token = _invite(client, conversation).json()["token"]
    first = client.post(
        "/api/invites/accept",
        json={"token": token, "user": {"username": "linus", "public_key": "D" * 44}},
    )
    second = client.post(
        "/api/invites/accept",
        json={"token": token, "user": {"username": "barbara", "public_key": "E" * 44}},
    )
    assert first.status_code == 200
    assert second.status_code == 410
    assert second.json()["detail"]["code"] == "invite_exhausted"


def test_unknown_token_is_404(client) -> None:
    response = client.post(
        "/api/invites/accept",
        json={"token": "x" * 32, "user": {"username": "linus", "public_key": "D" * 44}},
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "invite_not_found"
