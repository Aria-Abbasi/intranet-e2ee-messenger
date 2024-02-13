import { encryptBytes } from "./crypto/e2ee";

export interface Member {
  id: string;
  username: string;
  public_key: string;
}

export interface ServerMessage {
  id: string;
  conversation_id: string;
  sender_id: string;
  sender?: string;
  ciphertext: string;
  iv: string;
  kind: string;
  reply_to: string | null;
  created_at: number;
  expires_at: number | null;
}

export interface Conversation {
  id: string;
  title: string;
  created_at: number;
}

export const API_BASE = (import.meta.env.VITE_API_URL ?? "").replace(/\/$/, "");

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const payload: unknown = await response.json();
      if (payload && typeof payload === "object" && "detail" in payload) {
        const value = (payload as { detail: unknown }).detail;
        detail = typeof value === "string" ? value : JSON.stringify(value);
      }
    } catch {
      /* keep status text */
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export function createConversation(title: string, users: { username: string; public_key: string }[]): Promise<Conversation & { members: Member[] }> {
  return request("/api/conversations", { method: "POST", body: JSON.stringify({ title, members: users }) });
}

export function listMembers(conversationId: string): Promise<{ items: Member[] }> {
  return request(`/api/conversations/${encodeURIComponent(conversationId)}/members`);
}

export function listMessages(conversationId: string, limit = 100): Promise<{ items: ServerMessage[] }> {
  return request(`/api/conversations/${encodeURIComponent(conversationId)}/messages?limit=${limit}`);
}

export function postMessage(
  conversationId: string,
  ciphertext: string,
  iv: string,
  kind = "text",
  ttlSeconds?: number,
): Promise<{ id: string; created_at: number }> {
  return request("/api/messages", {
    method: "POST",
    body: JSON.stringify({
      conversation_id: conversationId,
      ciphertext,
      iv,
      kind,
      ttl_seconds: ttlSeconds ?? null,
    }),
  });
}

export function createInvite(conversationId: string, ttlSeconds = 3600): Promise<{ token: string; expires_at: number }> {
  return request("/api/invites", {
    method: "POST",
    body: JSON.stringify({ conversation_id: conversationId, ttl_seconds: ttlSeconds, max_uses: 1 }),
  });
}

export function acceptInvite(token: string, username: string, publicKey: string): Promise<{ conversation: Conversation; user_id: string }> {
  return request("/api/invites/accept", {
    method: "POST",
    body: JSON.stringify({ token, user: { username, public_key: publicKey } }),
  });
}

async function hex(buffer: ArrayBuffer): Promise<string> {
  return [...new Uint8Array(buffer)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

function decodeBase64(value: string): Uint8Array {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

export async function uploadFile(
  file: File,
  conversationId: string,
  key: CryptoKey,
  onProgress?: (fraction: number) => void,
): Promise<string> {
  const encrypted = await encryptBytes(key, new Uint8Array(await file.arrayBuffer()));
  const iv = decodeBase64(encrypted.iv);
  const ciphertext = decodeBase64(encrypted.ciphertext);
  const payload = new Uint8Array(iv.length + ciphertext.length);
  payload.set(iv);
  payload.set(ciphertext, iv.length);
  const digest = await hex(await crypto.subtle.digest("SHA-256", payload));
  const init = await request<{ upload_id: string; chunk_size: number; total_chunks: number }>("/api/uploads", {
    method: "POST",
    body: JSON.stringify({ conversation_id: conversationId, filename: file.name, size: payload.length, sha256: digest }),
  });
  for (let index = 0; index < init.total_chunks; index += 1) {
    const start = index * init.chunk_size;
    const chunk = new Blob([payload.slice(start, start + init.chunk_size)]);
    const response = await fetch(`${API_BASE}/api/uploads/${init.upload_id}/chunks/${index}`, {
      method: "PUT",
      body: chunk,
      headers: { "content-type": "application/octet-stream" },
    });
    if (!response.ok) throw new Error(`chunk ${index} upload failed`);
    onProgress?.((index + 1) / init.total_chunks);
  }
  await request(`/api/uploads/${init.upload_id}/complete`, { method: "POST" });
  return init.upload_id;
}

export async function downloadFile(uploadId: string): Promise<Uint8Array> {
  const response = await fetch(`${API_BASE}/api/files/${encodeURIComponent(uploadId)}`);
  if (!response.ok) throw new Error(`download failed: HTTP ${response.status}`);
  return new Uint8Array(await response.arrayBuffer());
}

export interface SocketHandlers {
  onOpen: () => void;
  onClose: () => void;
  onMessage: (message: ServerMessage) => void;
  onPresence: (users: string[]) => void;
  onTyping: (users: string[]) => void;
  onSignal: (from: string, payload: unknown) => void;
  onError: (message: string) => void;
}

export function connectSocket(
  conversationId: string,
  username: string,
  publicKey: string,
  handlers: SocketHandlers,
): WebSocket {
  const base = (import.meta.env.VITE_WS_URL ?? `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}`).replace(/\/$/, "");
  const socket = new WebSocket(`${base}/ws`);
  socket.onopen = () => {
    socket.send(JSON.stringify({ type: "hello", username, public_key: publicKey, conversation_id: conversationId }));
    handlers.onOpen();
  };
  socket.onclose = () => handlers.onClose();
  socket.onerror = () => handlers.onError("websocket error");
  socket.onmessage = (event: MessageEvent<string>) => {
    try {
      const payload = JSON.parse(event.data) as Record<string, unknown>;
      if (payload.type === "message") handlers.onMessage(payload as unknown as ServerMessage);
      else if (payload.type === "presence") handlers.onPresence((payload.users as string[]) ?? []);
      else if (payload.type === "typing") handlers.onTyping((payload.users as string[]) ?? []);
      else if (payload.type === "signal") handlers.onSignal(String(payload.from ?? ""), payload.payload);
      else if (payload.type === "error") handlers.onError(String(payload.message ?? "server error"));
    } catch {
      handlers.onError("invalid server frame");
    }
  };
  return socket;
}

export function sendSocket(socket: WebSocket, payload: Record<string, unknown>): void {
  if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(payload));
}
