# Intranet E2EE Messenger

A zero-CDN, end-to-end encrypted chat and mesh-calling app for air-gapped or
strict intranets. The server is a dumb ciphertext relay: it never receives a
plaintext message, a private key, or a decryption key. The browser generates
X25519 identities, derives per-conversation AES-GCM-256 keys with HKDF, and
keeps an offline outbox in IndexedDB until the WebSocket comes back.

```
React PWA ──WebSocket (ciphertext only)──▶ FastAPI hub ──▶ SQLite (WAL)
    │                                          │
    ├── IndexedDB: identity, outbox, cache     ├── resumable 256 KiB chunks
    └── WebRTC media (self-hosted coturn)      └── expiring invite links
```

## Problem

Teams on isolated networks cannot use SaaS chat: external CDNs, Google Fonts,
Gravatar avatars, and public STUN servers are often blocked *and* leak metadata.
Rolling your own chat usually means trusting the server with plaintext.

This project takes the opposite stance:

- **No external URL is allowed in the built bundle.** A CI script fails the build
  if `web/dist` references any third-party host (CDN, font, avatar, STUN).
- **The server is untrusted for content.** It stores base64 ciphertext + IV and
  routes WebSocket frames; decryption happens only in the browser.
- **Offline is the default, not an error.** Messages queue in IndexedDB and flush
  in order on reconnect; files resume from the last received chunk.
- **Self-hosted media.** coturn is part of `docker-compose.yml`; there is no
  fallback to `stun.l.google.com`.

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        UI[React PWA] --> CRYPTO[WebCrypto X25519 + HKDF + AES-GCM]
        UI --> OUTBOX[(IndexedDB outbox)]
        UI --> SW[Service Worker cache]
        UI <--> RTC[RTCPeerConnection]
    end
    UI <-->|ciphertext frames| WS[FastAPI /ws hub]
    WS --> DB[(SQLite WAL)]
    UI -->|REST history + uploads| API[FastAPI REST]
    API --> DB
    API --> CHUNKS[(chunk files)]
    RTC <-->|media| TURN[coturn]
    AUDIT[zero-CDN audit] -->|scans| DIST[web/dist]
```

## Cryptography

### Identity and conversation keys

```
identity:        (x, X = xG) over X25519, generated in the browser, stored in IndexedDB
shared secret:   S = X25519(x_self, X_peer)
conversation key: k = HKDF-SHA256(S, salt = SHA-256(conversation_id),
                                  info = "intranet-e2ee-messenger/v1", length = 32)
message:         iv ← 12 random bytes; c = AES-GCM-256(k, iv, plaintext)
safety number:   SHA-256(sort(X_a, X_b)) → first 25 bytes → 60 decimal digits
```

Both peers derive the same key because ECDH is symmetric and the salt binds the
key to the conversation ID. A message encrypted for room A cannot be decrypted
with the key for room B even by the same pair of identities. AES-GCM authenticates
the ciphertext; a flipped bit makes decryption throw.

The safety number is shown in the UI for out-of-band comparison (read it aloud or
compare in person). It changes if either identity key changes.

### What the server sees

The server stores `ciphertext`, `iv`, sender, conversation, kind, timestamps, and
optional expiry. It does not store public keys as secrets (they are public), and it
never receives private keys or derived conversation keys. Metadata — who talks to
whom and when — remains visible to the server; that is documented as a trade-off,
not hidden.

## Resumable encrypted uploads

Files are encrypted client-side with the conversation AES-GCM key before upload; the
transfer is chunked so a flaky intranet link can resume. The stored blob is
`iv(12 bytes) || ciphertext`, and `sha256` covers that ciphertext:

```
POST /api/uploads            {conversation_id, filename, size, sha256}
  → {upload_id, chunk_size: 262144, total_chunks}
PUT  /api/uploads/{id}/chunks/{index}   raw bytes, any order
GET  /api/uploads/{id}                  → received[], missing[]
POST /api/uploads/{id}/complete         → verifies sha256 + size, assembles
GET  /api/files/{id}                    → download
```

Out-of-order chunks are accepted; the status endpoint is the resume point. A
checksum mismatch resets the received set so the client re-uploads rather than
serving corrupt bytes. Completed files are streamed back with the original
filename.

## Invites and presence

`POST /api/invites` mints a 32-byte URL-safe token; only its SHA-256 hash is
stored, with `expires_at` and `max_uses`. Accepting an expired or exhausted token
returns `410` with `invite_expired`/`invite_exhausted`. Tokens are single-use by
default and can be scoped to 60 seconds–7 days.

The WebSocket hub maintains per-conversation presence, typing indicators, read
receipts, emoji reactions, and relays WebRTC signaling (`offer`, `answer`,
`candidate`, `hangup`). Disappearing messages carry `expires_at`; a sweeper deletes
expired rows every five seconds.

## WebRTC without public STUN

`web/src/webrtc/call.ts` creates an `RTCPeerConnection` with ICE servers from
`VITE_ICE_SERVERS` (empty by default → host candidates only). In Docker, coturn is
started with `deploy/turnserver.conf` and the browser is given:

```json
[{"urls":"turn:turn.intranet.local:3478","username":"messenger","credential":"..."}]
```

Signaling travels over the app's own authenticated WebSocket; media flows
peer-to-peer or through coturn when NAT traversal requires it. The audit script
rejects any external STUN/TURN URL in the bundle.

## Zero-CDN audit

```bash
python scripts/audit_zero_external_deps.py web/dist
```

The script scans every `.html/.js/.css/.webmanifest/.json/.svg` file for absolute
`http(s)` URLs and `stun:/turn:` endpoints, and exits non-zero with file:line:column
for any host outside `localhost`, `127.0.0.1`, and documented non-network
identifiers (`www.w3.org` namespaces, React error-decoder docs, `schema.org`). It is
wired into `make audit` and should run after every production build.

## Quickstart

```bash
git clone https://github.com/Aria-Abbasi/intranet-e2ee-messenger.git
cd intranet-e2ee-messenger

make install          # Python venv + dev deps
make test             # 35 pytest tests
cd web && npm install && npx vitest run && npm run build && cd ..

make run              # API on :8000
cd web && npm run dev # UI on :5173 (set VITE_API_URL=http://localhost:8000)
```

Open two browser profiles, create a room in one, copy its id, join it from the
other. Both peers must be members before the conversation key can be derived
(the UI shows the safety number once the peer's public key is available).

Docker:

```bash
docker compose up --build
# UI        http://localhost:8080
# API       http://localhost:8080/api/health (through nginx)
# coturn    3478/udp, 3478/tcp, 5349/tcp
```

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `HOST` | `127.0.0.1` | API bind address |
| `PORT` | `8000` | API port |
| `DATABASE_PATH` | `messenger.db` | SQLite file (WAL enabled) |
| `VITE_API_URL` | same origin | REST base URL for the SPA |
| `VITE_WS_URL` | same origin | WebSocket base URL for the SPA |
| `VITE_ICE_SERVERS` | empty | JSON array of self-hosted ICE servers |

coturn's realm and credentials live in `deploy/turnserver.conf` (mounted by Compose),
not in environment variables; change the demo credential before exposing TURN.

## Security and performance trade-offs

- **No user authentication.** The hub trusts the username + public key presented
  in `hello`. Deploy behind your intranet SSO/reverse proxy if identity matters;
  the crypto still protects content from the relay.
- **Metadata is visible.** The server sees conversation membership, message sizes,
  timestamps, and IP addresses. The design protects content, not traffic analysis.
- **One hub process.** Presence and WebSocket fan-out are in-memory; run one API
  worker or add a broker before scaling horizontally.
- **Chunk storage is local.** Uploads live on the API's filesystem; use a volume and
  back it up with the SQLite database.
- **Token in the URL.** Invite tokens are single-use and expiring, but appear in
  browser history and proxy logs; treat them as bearer secrets.
- **No forward secrecy.** Conversation keys are static per identity pair. Rotating
  identities (or adding a ratchet) is the next step; the UI's safety number makes
  key changes visible.
- **Performance.** SQLite WAL keeps writes cheap for an intranet room; ciphertext
  is stored once and history queries are indexed by conversation + timestamp.
  Chunked uploads bound memory to one 256 KiB chunk per request.

## Tests

```bash
make test             # 35 pytest tests (REST, chunks, invites, WS, audit)
make web-test         # tsc --noEmit + 14 vitest tests (X25519/AES-GCM, outbox)
make audit            # zero-external-URL bundle gate
```

The Python suite covers out-of-order chunk assembly and resume, checksum rollback,
invite expiry/replay, WebSocket broadcast/presence/typing/signaling, REST
validation, and the audit's positive/negative fixtures. The Vitest suite covers
X25519 key agreement, HKDF domain separation, AES-GCM tamper rejection, stored
identity round-trips, safety-number determinism, and ordered outbox flush.

## Repository layout

```
server/
├── app.py        # REST + WebSocket routes
├── hub.py        # presence, typing, receipts, reactions, signaling
├── db.py         # SQLite WAL schema
├── chunks.py     # resumable 256 KiB uploads
├── invites.py    # hashed, expiring, single-use tokens
└── schemas.py    # strict Pydantic models
web/
├── src/crypto/   # X25519 + HKDF + AES-GCM + safety numbers
├── src/storage/  # IndexedDB outbox and identity storage
├── src/webrtc/   # RTCPeerConnection + signaling
├── src/App.tsx   # chat, presence, invites, uploads, calls
└── public/       # manifest + service worker
scripts/audit_zero_external_deps.py
deploy/turnserver.conf
tests/            # pytest suites
```

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2024 Aria Abbasi.
