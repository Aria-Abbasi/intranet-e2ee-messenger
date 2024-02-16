"""WebSocket hub: broadcast, presence, typing, and relayed call signals."""

from __future__ import annotations


def _hello(conversation_id: str, username: str, key: str) -> dict:
    return {
        "type": "hello",
        "username": username,
        "public_key": key,
        "conversation_id": conversation_id,
    }


def test_two_clients_receive_broadcast_messages(client, conversation) -> None:
    conversation_id = conversation["id"]
    with client.websocket_connect("/ws") as ada:
        ada.send_json(_hello(conversation_id, "ada", "A" * 44))
        assert ada.receive_json()["type"] == "welcome"
        ada.receive_json()  # presence update

        with client.websocket_connect("/ws") as grace:
            grace.send_json(_hello(conversation_id, "grace", "B" * 44))
            assert grace.receive_json()["type"] == "welcome"
            ada.receive_json()  # grace joined presence
            grace.receive_json()  # presence broadcast

            ada.send_json(
                {"type": "message", "ciphertext": "cipher", "iv": "0123456789ab", "kind": "text"}
            )
            received_by_grace = grace.receive_json()
            assert received_by_grace["type"] == "message"
            assert received_by_grace["ciphertext"] == "cipher"
            assert received_by_grace["sender"] == "ada"

            # The sender must not receive its own broadcast (no duplicate echo).
            grace.send_json(
                {"type": "message", "ciphertext": "reply", "iv": "0123456789ab", "kind": "text"}
            )
            received_by_ada = ada.receive_json()
            assert received_by_ada["ciphertext"] == "reply"


def test_unknown_message_reference_returns_structured_error(client, conversation) -> None:
    conversation_id = conversation["id"]
    with client.websocket_connect("/ws") as ada:
        ada.send_json(_hello(conversation_id, "ada", "A" * 44))
        ada.receive_json()
        ada.receive_json()
        ada.send_json({"type": "read", "message_id": "m_missing"})
        first = ada.receive_json()
        assert first["type"] == "error"
        assert first["code"] == "message_not_found"
        # The session stays open: a second bad reference produces a second error.
        ada.send_json({"type": "reaction", "message_id": "m_missing", "emoji": "👍"})
        second = ada.receive_json()
        assert second["code"] == "message_not_found"


def test_typing_is_relayed_to_peers_only(client, conversation) -> None:
    conversation_id = conversation["id"]
    with client.websocket_connect("/ws") as ada, client.websocket_connect("/ws") as grace:
        ada.send_json(_hello(conversation_id, "ada", "A" * 44))
        ada.receive_json()
        ada.receive_json()
        grace.send_json(_hello(conversation_id, "grace", "B" * 44))
        grace.receive_json()
        ada.receive_json()
        grace.receive_json()

        ada.send_json({"type": "typing"})
        typing = grace.receive_json()
        assert typing["type"] == "typing"
        assert "ada" in typing["users"]


def test_call_signal_is_relayed(client, conversation) -> None:
    conversation_id = conversation["id"]
    with client.websocket_connect("/ws") as ada, client.websocket_connect("/ws") as grace:
        for socket, name, key in ((ada, "ada", "A" * 44), (grace, "grace", "B" * 44)):
            socket.send_json(_hello(conversation_id, name, key))
            socket.receive_json()
        # ada: welcome + presence(ada) + presence(grace); grace: welcome + presence(grace).
        ada.receive_json()
        ada.receive_json()
        grace.receive_json()
        ada.send_json({"type": "signal", "payload": {"sdp": "offer", "call": "abc"}})
        signal = grace.receive_json()
        assert signal["type"] == "signal"
        assert signal["from"] == "ada"
        assert signal["payload"]["call"] == "abc"


def test_disconnect_broadcasts_presence(client, conversation) -> None:
    conversation_id = conversation["id"]
    with client.websocket_connect("/ws") as ada:
        ada.send_json(_hello(conversation_id, "ada", "A" * 44))
        ada.receive_json()
        ada.receive_json()
        with client.websocket_connect("/ws") as grace:
            grace.send_json(_hello(conversation_id, "grace", "B" * 44))
            grace.receive_json()
            ada.receive_json()
            grace.receive_json()
        presence = ada.receive_json()
        assert presence["type"] == "presence"
        assert presence["users"] == ["ada"]
