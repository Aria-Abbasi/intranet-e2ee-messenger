import { describe, expect, it } from "vitest";

import {
  decryptBytes,
  decryptMessage,
  deriveConversationKey,
  encryptBytes,
  encryptMessage,
  exportIdentity,
  exportPublicKey,
  formatSafetyNumber,
  generateIdentity,
  importIdentity,
  importPublicKey,
  safetyNumber,
} from "../src/crypto/e2ee";

async function pair() {
  const alice = await generateIdentity();
  const bob = await generateIdentity();
  const alicePub = await exportPublicKey(alice.publicKey);
  const bobPub = await exportPublicKey(bob.publicKey);
  const aliceKey = await deriveConversationKey(alice.privateKey, await importPublicKey(bobPub), "c_1");
  const bobKey = await deriveConversationKey(bob.privateKey, await importPublicKey(alicePub), "c_1");
  return { alice, bob, alicePub, bobPub, aliceKey, bobKey };
}

describe("X25519 + HKDF + AES-GCM", () => {
  it("derives the same conversation key on both sides", async () => {
    const { aliceKey, bobKey } = await pair();
    const payload = await encryptMessage(aliceKey, "hello grace");
    expect(await decryptMessage(bobKey, payload)).toBe("hello grace");
  });

  it("produces a random IV per message", async () => {
    const { aliceKey } = await pair();
    const first = await encryptMessage(aliceKey, "same text");
    const second = await encryptMessage(aliceKey, "same text");
    expect(first.iv).not.toBe(second.iv);
    expect(first.ciphertext).not.toBe(second.ciphertext);
  });

  it("rejects tampered ciphertext", async () => {
    const { aliceKey, bobKey } = await pair();
    const payload = await encryptMessage(aliceKey, "tamper me");
    const bytes = atob(payload.ciphertext).split("");
    bytes[0] = String.fromCharCode(bytes[0].charCodeAt(0) ^ 0x01);
    const tampered = { ...payload, ciphertext: btoa(bytes.join("")) };
    await expect(decryptMessage(bobKey, tampered)).rejects.toThrow();
  });

  it("rejects a ciphertext from another conversation", async () => {
    const { alice, bob, bobPub, alicePub } = await pair();
    const other = await deriveConversationKey(alice.privateKey, await importPublicKey(bobPub), "c_2");
    const payload = await encryptMessage(other, "wrong room");
    const correct = await deriveConversationKey(bob.privateKey, await importPublicKey(alicePub), "c_1");
    await expect(decryptMessage(correct, payload)).rejects.toThrow();
    expect(alice).toBeDefined();
    expect(bob).toBeDefined();
  });

  it("encrypts and decrypts attachment bytes", async () => {
    const { aliceKey, bobKey } = await pair();
    const plaintext = new Uint8Array([0, 1, 2, 250, 255, 42]);
    const payload = await encryptBytes(aliceKey, plaintext);
    const restored = await decryptBytes(bobKey, payload);
    expect(Array.from(restored)).toEqual(Array.from(plaintext));
  });

  it("rejects tampered attachment bytes", async () => {
    const { aliceKey, bobKey } = await pair();
    const payload = await encryptBytes(aliceKey, new Uint8Array([1, 2, 3, 4]));
    const bytes = atob(payload.ciphertext).split("");
    bytes[1] = String.fromCharCode(bytes[1].charCodeAt(0) ^ 0xFF);
    await expect(
      decryptBytes(bobKey, { ...payload, ciphertext: btoa(bytes.join("")) }),
    ).rejects.toThrow();
  });

  it("round-trips a stored identity", async () => {
    const identity = await generateIdentity();
    const stored = await exportIdentity(identity);
    const restored = await importIdentity(stored);
    const payload = await encryptMessage(
      await deriveConversationKey(restored.privateKey, restored.publicKey, "self"),
      "restored",
    );
    const key = await deriveConversationKey(restored.privateKey, restored.publicKey, "self");
    expect(await decryptMessage(key, payload)).toBe("restored");
  });
});

describe("safety numbers", () => {
  it("is a deterministic 60-digit value", async () => {
    const { alicePub, bobPub } = await pair();
    const first = await safetyNumber(alicePub, bobPub);
    const second = await safetyNumber(bobPub, alicePub);
    expect(first).toBe(second);
    expect(first).toMatch(/^\d{60}$/);
  });

  it("differs for different identities", async () => {
    const first = await pair();
    const second = await pair();
    const a = await safetyNumber(first.alicePub, first.bobPub);
    const b = await safetyNumber(second.alicePub, second.bobPub);
    expect(a).not.toBe(b);
  });

  it("formats in groups of five", async () => {
    const { alicePub, bobPub } = await pair();
    const formatted = formatSafetyNumber(await safetyNumber(alicePub, bobPub));
    expect(formatted.split(" ")).toHaveLength(12);
    expect(formatted.replace(/ /g, "")).toHaveLength(60);
  });
});
