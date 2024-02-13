import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  Conversation,
  Member,
  ServerMessage,
  acceptInvite,
  createConversation,
  createInvite,
  downloadFile,
  listMembers,
  listMessages,
  postMessage,
  uploadFile,
  connectSocket,
  sendSocket,
} from "./api";
import {
  EncryptedPayload,
  decryptFileBytes,
  decryptMessage,
  deriveConversationKey,
  encryptMessage,
  exportIdentity,
  exportPublicKey,
  formatSafetyNumber,
  generateIdentity,
  importIdentity,
  importPublicKey,
  safetyNumber,
} from "./crypto/e2ee";
import { IndexedDbOutbox, OutboxQueue, loadIdentity, saveIdentity } from "./storage/offline_db";
import { CallSession, CallSignal, CallState } from "./webrtc/call";

interface DisplayMessage {
  id: string;
  sender: string;
  text: string;
  own: boolean;
  at: number;
}

export default function App() {
  const [username, setUsername] = useState("ada");
  const [roomInput, setRoomInput] = useState("");
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [identity, setIdentity] = useState<CryptoKeyPair | null>(null);
  const [publicKey, setPublicKey] = useState("");
  const [messages, setMessages] = useState<DisplayMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [presence, setPresence] = useState<string[]>([]);
  const [typing, setTyping] = useState<string[]>([]);
  const [status, setStatus] = useState<"offline" | "connecting" | "online">("offline");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [callState, setCallState] = useState<CallState>("idle");
  const [uploading, setUploading] = useState(0);
  const [lastUpload, setLastUpload] = useState<{ id: string; name: string } | null>(null);
  const [pendingInvite, setPendingInvite] = useState("");
  const [fingerprint, setFingerprint] = useState("");

  const socketRef = useRef<WebSocket | null>(null);
  const keyRef = useRef<CryptoKey | null>(null);
  const outboxRef = useRef<OutboxQueue | null>(null);
  const callRef = useRef<CallSession | null>(null);
  const localVideo = useRef<HTMLVideoElement | null>(null);
  const remoteVideo = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    void (async () => {
      const stored = await loadIdentity();
      const pair = stored ? await importIdentity(stored) : await generateIdentity();
      if (!stored) await saveIdentity(await exportIdentity(pair));
      setIdentity(pair);
      setPublicKey(await exportPublicKey(pair.publicKey));
    })().catch((cause: unknown) => setError(cause instanceof Error ? cause.message : "identity failed"));
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const token = params.get("invite");
    if (token) setPendingInvite(token);
  }, []);

  const acceptPendingInvite = async () => {
    if (!pendingInvite || !publicKey) return;
    try {
      const result = await acceptInvite(pendingInvite, username, publicKey);
      setConversation({
        id: result.conversation.id,
        title: result.conversation.title,
        created_at: result.conversation.created_at,
      });
      setPendingInvite("");
      window.history.replaceState(null, "", window.location.pathname);
      setNotice("Invite accepted. Share your safety number out of band.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "invite could not be accepted");
    }
  };

  useEffect(() => {
    if (!conversation || !identity) return;
    let cancelled = false;
    void (async () => {
      try {
        const listing = await listMembers(conversation.id);
        if (cancelled) return;
        setMembers(listing.items);
        const peer = listing.items.find((member) => member.username !== username);
        if (peer) {
          const key = await deriveConversationKey(
            identity.privateKey,
            await importPublicKey(peer.public_key),
            conversation.id,
          );
          keyRef.current = key;
          setFingerprint(formatSafetyNumber(await safetyNumber(publicKey, peer.public_key)));
          const history = await listMessages(conversation.id);
          const decoded: DisplayMessage[] = [];
          for (const item of history.items) {
            try {
              const text = await decryptMessage(key, { iv: item.iv, ciphertext: item.ciphertext });
              decoded.push({
                id: item.id,
                sender: item.sender_id === "rest" ? "peer" : item.sender_id,
                text,
                own: false,
                at: item.created_at,
              });
            } catch {
              decoded.push({ id: item.id, sender: "unknown", text: "[undecryptable]", own: false, at: item.created_at });
            }
          }
          setMessages(decoded);
        }
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "could not load conversation");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [conversation, identity, username, publicKey]);

  const appendMessage = useCallback((message: DisplayMessage) => {
    setMessages((current) => (current.some((item) => item.id === message.id) ? current : [...current, message]));
  }, []);

  useEffect(() => {
    if (!conversation || !identity || !publicKey) return;
    const queue = new OutboxQueue(new IndexedDbOutbox(), async (item) => {
      await postMessage(
        String(item.payload.conversation_id),
        String(item.payload.ciphertext),
        String(item.payload.iv),
        "text",
      );
    });
    outboxRef.current = queue;

    const socket = connectSocket(conversation.id, username, publicKey, {
      onOpen: () => {
        setStatus("online");
        setError("");
        void queue.flush();
      },
      onClose: () => setStatus("offline"),
      onPresence: (users) => setPresence(users),
      onTyping: (users) => setTyping(users.filter((name) => name !== username)),
      onError: (message) => setError(message),
      onSignal: (from, payload) => {
        if (from !== username && callRef.current) {
          void callRef.current.handle(payload as CallSignal);
        }
      },
      onMessage: (message: ServerMessage) => {
        void (async () => {
          const key = keyRef.current;
          if (!key) return;
          try {
            const text = await decryptMessage(key, { iv: message.iv, ciphertext: message.ciphertext });
            appendMessage({
              id: message.id,
              sender: message.sender ?? "peer",
              text,
              own: (message.sender ?? "") === username,
              at: message.created_at,
            });
          } catch {
            appendMessage({ id: message.id, sender: "unknown", text: "[undecryptable]", own: false, at: message.created_at });
          }
        })();
      },
    });
    socketRef.current = socket;
    setStatus("connecting");
    return () => {
      socket.close();
      socketRef.current = null;
    };
  }, [conversation, identity, publicKey, username, appendMessage]);

  const createRoom = async () => {
    if (!identity) return;
    try {
      const created = await createConversation(`${username}'s room`, [
        { username, public_key: publicKey },
      ]);
      setConversation({ id: created.id, title: created.title, created_at: created.created_at });
      setNotice("Room created. Share the invite link with your peer.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "could not create room");
    }
  };

  const joinRoom = async () => {
    if (!roomInput.trim()) return;
    setConversation({ id: roomInput.trim(), title: roomInput.trim(), created_at: Date.now() / 1000 });
  };

  const send = async () => {
    const key = keyRef.current;
    const socket = socketRef.current;
    if (!key || !conversation || !draft.trim()) return;
    const payload: EncryptedPayload = await encryptMessage(key, draft.trim());
    const text = draft.trim();
    setDraft("");
    try {
      if (socket && socket.readyState === WebSocket.OPEN) {
        sendSocket(socket, { type: "message", ciphertext: payload.ciphertext, iv: payload.iv, kind: "text" });
      } else if (outboxRef.current) {
        await outboxRef.current.enqueue({
          id: crypto.randomUUID(),
          conversationId: conversation.id,
          payload: {
            conversation_id: conversation.id,
            ciphertext: payload.ciphertext,
            iv: payload.iv,
          },
          createdAt: Date.now(),
        });
        setNotice("Offline: message queued and will send on reconnect.");
      }
      appendMessage({
        id: crypto.randomUUID(),
        sender: username,
        text,
        own: true,
        at: Date.now() / 1000,
      });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "send failed");
    }
  };

  const onTyping = () => {
    const socket = socketRef.current;
    if (socket) sendSocket(socket, { type: "typing" });
  };

  const onFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    const key = keyRef.current;
    if (!file || !conversation || !key) return;
    try {
      setUploading(0.01);
      const uploadId = await uploadFile(file, conversation.id, key, setUploading);
      setLastUpload({ id: uploadId, name: file.name });
      setNotice(`Uploaded encrypted ${file.name}`);
      setUploading(0);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "upload failed");
      setUploading(0);
    }
  };

  const downloadLast = async () => {
    const key = keyRef.current;
    if (!key || !lastUpload) return;
    try {
      const payload = await downloadFile(lastUpload.id);
      const plaintext = await decryptFileBytes(key, payload);
      const buffer = plaintext.buffer.slice(
        plaintext.byteOffset,
        plaintext.byteOffset + plaintext.byteLength,
      ) as ArrayBuffer;
      const url = URL.createObjectURL(new Blob([buffer]));
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = lastUpload.name;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "download failed");
    }
  };

  const startCall = async (video: boolean) => {
    const socket = socketRef.current;
    if (!socket || !conversation) return;
    const session = new CallSession(
      (signal) => sendSocket(socket, { type: "signal", payload: signal }),
      setCallState,
      (stream) => {
        if (remoteVideo.current) remoteVideo.current.srcObject = stream;
      },
    );
    callRef.current = session;
    try {
      const stream = await session.start(video);
      if (localVideo.current) localVideo.current.srcObject = stream;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "camera/microphone unavailable");
    }
  };

  const endCall = () => {
    callRef.current?.close();
    callRef.current = null;
  };

  const makeInvite = async () => {
    if (!conversation) return;
    try {
      const result = await createInvite(conversation.id);
      setNotice(
        `Invite: ${location.origin}?invite=${encodeURIComponent(result.token)}&room=${encodeURIComponent(conversation.id)}`,
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "invite failed");
    }
  };

  const sortedMessages = useMemo(() => [...messages].sort((left, right) => left.at - right.at), [messages]);

  if (!conversation) {
    return (
      <main className="gate">
        <h1>Intranet E2EE Messenger</h1>
        <p className="muted">Keys are generated in this browser. The server only stores ciphertext.</p>
        <label>
          Display name
          <input value={username} onChange={(event) => setUsername(event.target.value)} />
        </label>
        <div className="row">
          <button type="button" onClick={() => void createRoom()} disabled={!identity}>Create room</button>
        </div>
        <label>
          Join existing room
          <input value={roomInput} onChange={(event) => setRoomInput(event.target.value)} placeholder="c_..." />
        </label>
        <button type="button" onClick={() => void joinRoom()} disabled={!roomInput.trim()}>Join</button>
        {pendingInvite ? (
          <div className="invite" role="status">
            <p>You opened an invite link. Choose a display name, then accept.</p>
            <button type="button" onClick={() => void acceptPendingInvite()} disabled={!publicKey}>
              Accept invite
            </button>
          </div>
        ) : null}
        {error ? <p className="error" role="alert">{error}</p> : null}
      </main>
    );
  }

  return (
    <main className="shell">
      <header className="topbar">
        <div>
          <h1>{conversation.title}</h1>
          <p className="muted">
            {status} · {presence.length} online · {members.length} members
          </p>
        </div>
        <div className="row">
          <button type="button" onClick={() => void makeInvite()}>Invite</button>
          <button type="button" onClick={() => void startCall(false)}>Voice call</button>
          <button type="button" onClick={() => void startCall(true)}>Video call</button>
          <button type="button" className="ghost" onClick={endCall}>End</button>
        </div>
      </header>

      {fingerprint ? (
        <section className="fingerprint">
          <strong>Safety number</strong>
          <code>{fingerprint}</code>
          <span className="muted">Compare out of band before sharing secrets.</span>
        </section>
      ) : null}

      {notice ? <div className="notice" role="status">{notice}</div> : null}
      {error ? <div className="error" role="alert">{error}</div> : null}

      <section className="chat">
        <div className="messages" aria-live="polite">
          {sortedMessages.length === 0 ? (
            <p className="muted">No messages yet. Say hello — it will be encrypted before leaving this tab.</p>
          ) : (
            sortedMessages.map((message) => (
              <article key={message.id} className={`bubble ${message.own ? "own" : ""}`}>
                <span className="sender">{message.sender}</span>
                <p>{message.text}</p>
                <time>{new Date(message.at * 1000).toLocaleTimeString()}</time>
              </article>
            ))
          )}
        </div>

        <div className="composer">
          <textarea
            value={draft}
            onChange={(event) => {
              setDraft(event.target.value);
              onTyping();
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void send();
              }
            }}
            placeholder="Write an encrypted message…"
            rows={3}
          />
          <div className="composer-actions">
            <label className="file">
              Attach
              <input type="file" onChange={(event) => void onFile(event)} hidden />
            </label>
            {lastUpload ? (
              <button type="button" className="ghost" onClick={() => void downloadLast()}>
                Download {lastUpload.name}
              </button>
            ) : null}
            {uploading > 0 ? <span className="muted">{Math.round(uploading * 100)}%</span> : null}
            <button type="button" onClick={() => void send()} disabled={!draft.trim()}>Send</button>
          </div>
          {typing.length > 0 ? <p className="muted">{typing.join(", ")} typing…</p> : null}
        </div>
      </section>

      {callState !== "idle" && callState !== "closed" ? (
        <section className="call">
          <span className="pill">{callState}</span>
          <video ref={localVideo} autoPlay muted playsInline />
          <video ref={remoteVideo} autoPlay playsInline />
        </section>
      ) : null}
    </main>
  );
}
