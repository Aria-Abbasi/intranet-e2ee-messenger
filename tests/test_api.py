"""REST behaviour: conversations, messages, receipts, and health."""

from __future__ import annotations


def test_health_reports_counts(client) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["conversations"] == 0


def test_create_and_list_conversations(client, conversation) -> None:
    assert conversation["id"].startswith("c_")
    assert len(conversation["members"]) == 2
    listing = client.get("/api/conversations").json()
    assert listing["items"][0]["id"] == conversation["id"]
    members = client.get(f"/api/conversations/{conversation['id']}/members").json()["items"]
    assert {member["username"] for member in members} == {"ada", "grace"}


def test_duplicate_username_with_new_key_is_rejected(client, conversation) -> None:
    response = client.post(
        "/api/conversations",
        json={"title": "other", "members": [{"username": "ada", "public_key": "C" * 44}]},
    )
    assert response.status_code == 409


def test_post_message_and_list(client, conversation) -> None:
    response = client.post(
        "/api/messages",
        json={
            "conversation_id": conversation["id"],
            "ciphertext": "base64-ciphertext",
            "iv": "base64-iv-value",
            "kind": "text",
        },
    )
    assert response.status_code == 201
    message = response.json()
    listing = client.get(f"/api/conversations/{conversation['id']}/messages").json()
    assert listing["items"][0]["id"] == message["id"]
    assert listing["items"][0]["ciphertext"] == "base64-ciphertext"


def test_message_to_unknown_conversation_is_404(client) -> None:
    response = client.post(
        "/api/messages",
        json={"conversation_id": "c_missing", "ciphertext": "x", "iv": "0123456789ab"},
    )
    assert response.status_code == 404


def test_message_validation_rejects_extra_fields(client, conversation) -> None:
    response = client.post(
        "/api/messages",
        json={
            "conversation_id": conversation["id"],
            "ciphertext": "x",
            "iv": "0123456789ab",
            "plaintext": "leak",
        },
    )
    assert response.status_code == 422


def test_pagination_survives_equal_timestamps(client, conversation) -> None:
    for index in range(5):
        client.post(
            "/api/messages",
            json={
                "conversation_id": conversation["id"],
                "ciphertext": f"m{index}",
                "iv": "0123456789ab",
            },
        )
    first = client.get(f"/api/conversations/{conversation['id']}/messages?limit=2").json()["items"]
    assert len(first) == 2
    cursor = first[0]
    second = client.get(
        f"/api/conversations/{conversation['id']}/messages"
        f"?limit=2&before={cursor['created_at']}&before_id={cursor['id']}"
    ).json()["items"]
    assert len(second) == 2
    third = client.get(
        f"/api/conversations/{conversation['id']}/messages"
        f"?limit=2&before={second[0]['created_at']}&before_id={second[0]['id']}"
    ).json()["items"]
    assert len(third) == 1
    ids = {item["id"] for item in first + second + third}
    assert len(ids) == 5


def test_unknown_references_return_404(client, conversation) -> None:
    reaction = client.post("/api/reactions", json={"message_id": "m_missing", "emoji": "👍"})
    receipt = client.post("/api/receipts", json={"message_id": "m_missing"})
    upload = client.post(
        "/api/uploads",
        json={"conversation_id": "c_missing", "filename": "x", "size": 1, "sha256": "0" * 64},
    )
    assert reaction.status_code == 404
    assert receipt.status_code == 404
    assert upload.status_code == 404


def test_reactions_and_receipts_are_idempotent(client, conversation) -> None:
    message = client.post(
        "/api/messages",
        json={"conversation_id": conversation["id"], "ciphertext": "x", "iv": "0123456789ab"},
    ).json()
    first = client.post("/api/reactions", json={"message_id": message["id"], "emoji": "👍"})
    second = client.post("/api/reactions", json={"message_id": message["id"], "emoji": "👍"})
    assert first.status_code == second.status_code == 201
    receipt = client.post("/api/receipts", json={"message_id": message["id"]})
    assert receipt.status_code == 201
