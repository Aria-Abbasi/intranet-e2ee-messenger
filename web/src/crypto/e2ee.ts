/**
 * Browser-native E2EE for the messenger.
 *
 * - Identity and ephemeral keys are X25519 (WebCrypto).
 * - A per-conversation AES-GCM-256 key is derived with ECDH + HKDF-SHA256.
 * - The server only ever receives base64 ciphertext and the 12-byte IV.
 * - Safety numbers are a 60-digit fingerprint of both identity keys.
 */

const INFO = new TextEncoder().encode("intranet-e2ee-messenger/v1");

export interface EncryptedPayload {
  iv: string;
  ciphertext: string;
}

export interface StoredIdentity {
  publicKey: string;
  privateKey: string;
}

function toBase64(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

function fromBase64(value: string): Uint8Array {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

function toBuffer(bytes: Uint8Array): ArrayBuffer {
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
}

export async function generateIdentity(): Promise<CryptoKeyPair> {
  return crypto.subtle.generateKey({ name: "X25519" }, true, ["deriveBits"]) as Promise<CryptoKeyPair>;
}

export async function exportPublicKey(pair: CryptoKey): Promise<string> {
  const raw = await crypto.subtle.exportKey("raw", pair);
  return toBase64(new Uint8Array(raw));
}

export async function exportIdentity(pair: CryptoKeyPair): Promise<StoredIdentity> {
  const publicKey = await exportPublicKey(pair.publicKey);
  const jwk = await crypto.subtle.exportKey("jwk", pair.privateKey);
  return { publicKey, privateKey: JSON.stringify(jwk) };
}

export async function importIdentity(stored: StoredIdentity): Promise<CryptoKeyPair> {
  const privateKey = await crypto.subtle.importKey(
    "jwk",
    JSON.parse(stored.privateKey) as JsonWebKey,
    { name: "X25519" },
    true,
    ["deriveBits"],
  );
  const publicKey = await importPublicKey(stored.publicKey);
  return { publicKey, privateKey } as CryptoKeyPair;
}

export async function importPublicKey(value: string): Promise<CryptoKey> {
  return crypto.subtle.importKey("raw", toBuffer(fromBase64(value)), { name: "X25519" }, true, []);
}

export async function deriveConversationKey(
  privateKey: CryptoKey,
  peerPublicKey: CryptoKey,
  conversationId: string,
): Promise<CryptoKey> {
  const shared = await crypto.subtle.deriveBits(
    { name: "X25519", public: peerPublicKey },
    privateKey,
    256,
  );
  const material = await crypto.subtle.importKey("raw", shared, "HKDF", false, ["deriveKey"]);
  const salt = await crypto.subtle.digest(
    "SHA-256",
    toBuffer(new TextEncoder().encode(conversationId)),
  );
  return crypto.subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt, info: INFO },
    material,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
}

export async function encryptMessage(key: CryptoKey, plaintext: string): Promise<EncryptedPayload> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ciphertext = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    key,
    toBuffer(new TextEncoder().encode(plaintext)),
  );
  return { iv: toBase64(iv), ciphertext: toBase64(new Uint8Array(ciphertext)) };
}

export async function encryptBytes(key: CryptoKey, data: Uint8Array): Promise<EncryptedPayload> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ciphertext = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    key,
    toBuffer(data),
  );
  return { iv: toBase64(iv), ciphertext: toBase64(new Uint8Array(ciphertext)) };
}

export async function decryptBytes(key: CryptoKey, payload: EncryptedPayload): Promise<Uint8Array> {
  const plaintext = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: toBuffer(fromBase64(payload.iv)) },
    key,
    toBuffer(fromBase64(payload.ciphertext)),
  );
  return new Uint8Array(plaintext);
}

export async function decryptMessage(key: CryptoKey, payload: EncryptedPayload): Promise<string> {
  const plaintext = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: toBuffer(fromBase64(payload.iv)) },
    key,
    toBuffer(fromBase64(payload.ciphertext)),
  );
  return new TextDecoder().decode(plaintext);
}

/** Decrypt an iv-prefixed attachment blob (12-byte IV followed by ciphertext). */
export async function decryptFileBytes(key: CryptoKey, data: Uint8Array): Promise<Uint8Array> {
  const iv = data.slice(0, 12);
  const ciphertext = data.slice(12);
  return decryptBytes(key, { iv: toBase64(iv), ciphertext: toBase64(ciphertext) });
}

/** 60-digit safety number derived from both identity public keys. */
export async function safetyNumber(left: string, right: string): Promise<string> {
  const [first, second] = [left, right].sort();
  const digest = await crypto.subtle.digest(
    "SHA-256",
    toBuffer(new TextEncoder().encode(`${first}|${second}`)),
  );
  const bytes = new Uint8Array(digest).slice(0, 25);
  let value = 0n;
  for (const byte of bytes) value = (value << 8n) | BigInt(byte);
  return (value % 10n ** 60n).toString().padStart(60, "0");
}

export function formatSafetyNumber(value: string): string {
  return value.match(/.{1,5}/g)?.join(" ") ?? value;
}
