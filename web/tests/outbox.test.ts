import { describe, expect, it } from "vitest";

import { MemoryOutbox, OutboxItem, OutboxQueue } from "../src/storage/offline_db";

function item(id: string, createdAt: number): OutboxItem {
  return { id, conversationId: "c_1", payload: { text: id }, createdAt };
}

describe("OutboxQueue", () => {
  it("flushes in creation order", async () => {
    const store = new MemoryOutbox();
    const sent: string[] = [];
    const queue = new OutboxQueue(store, async (entry) => {
      sent.push(entry.id);
    });
    await queue.enqueue(item("b", 2));
    await queue.enqueue(item("a", 1));
    await queue.enqueue(item("c", 3));
    expect(await queue.flush()).toBe(3);
    expect(sent).toEqual(["a", "b", "c"]);
    expect(await queue.pending()).toHaveLength(0);
  });

  it("stops at the first failure and keeps the failed item", async () => {
    const store = new MemoryOutbox();
    const sent: string[] = [];
    const queue = new OutboxQueue(store, async (entry) => {
      if (entry.id === "b") throw new Error("offline");
      sent.push(entry.id);
    });
    for (const entry of [item("a", 1), item("b", 2), item("c", 3)]) await queue.enqueue(entry);
    expect(await queue.flush()).toBe(1);
    expect(sent).toEqual(["a"]);
    expect((await queue.pending()).map((entry) => entry.id)).toEqual(["b", "c"]);
  });

  it("can resume after a failure", async () => {
    const store = new MemoryOutbox();
    let offline = true;
    const sent: string[] = [];
    const queue = new OutboxQueue(store, async (entry) => {
      if (offline) throw new Error("offline");
      sent.push(entry.id);
    });
    await queue.enqueue(item("a", 1));
    expect(await queue.flush()).toBe(0);
    offline = false;
    expect(await queue.flush()).toBe(1);
    expect(sent).toEqual(["a"]);
  });

  it("does not duplicate sends when flushed twice", async () => {
    const store = new MemoryOutbox();
    const sent: string[] = [];
    const queue = new OutboxQueue(store, async (entry) => {
      sent.push(entry.id);
    });
    await queue.enqueue(item("a", 1));
    await queue.flush();
    await queue.flush();
    expect(sent).toEqual(["a"]);
  });
});
