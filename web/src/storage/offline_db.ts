/**
 * Local-first storage: an ordered outbox plus IndexedDB-backed adapters.
 *
 * The queue is deliberately transport-agnostic so it can be unit-tested with a
 * memory adapter and swapped for IndexedDB in the browser.
 */

export interface OutboxItem {
  id: string;
  conversationId: string;
  payload: Record<string, unknown>;
  createdAt: number;
}

export interface OutboxStore {
  add(item: OutboxItem): Promise<void>;
  all(): Promise<OutboxItem[]>;
  remove(id: string): Promise<void>;
  clear(): Promise<void>;
}

export class MemoryOutbox implements OutboxStore {
  private items: OutboxItem[] = [];

  async add(item: OutboxItem): Promise<void> {
    this.items.push(item);
  }

  async all(): Promise<OutboxItem[]> {
    return [...this.items].sort((left, right) => left.createdAt - right.createdAt);
  }

  async remove(id: string): Promise<void> {
    this.items = this.items.filter((item) => item.id !== id);
  }

  async clear(): Promise<void> {
    this.items = [];
  }
}

const DB_NAME = "e2ee-messenger";
const STORE = "outbox";

function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE)) {
        request.result.createObjectStore(STORE, { keyPath: "id" });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("IndexedDB open failed"));
  });
}

function transaction<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return openDatabase().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const tx = db.transaction(STORE, mode);
        const request = run(tx.objectStore(STORE));
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error ?? new Error("IndexedDB request failed"));
        tx.oncomplete = () => db.close();
      }),
  );
}

export class IndexedDbOutbox implements OutboxStore {
  async add(item: OutboxItem): Promise<void> {
    await transaction("readwrite", (store) => store.put(item));
  }

  async all(): Promise<OutboxItem[]> {
    const items = await transaction<OutboxItem[]>("readonly", (store) => store.getAll());
    return items.sort((left, right) => left.createdAt - right.createdAt);
  }

  async remove(id: string): Promise<void> {
    await transaction("readwrite", (store) => store.delete(id));
  }

  async clear(): Promise<void> {
    await transaction("readwrite", (store) => store.clear());
  }
}

export class OutboxQueue {
  constructor(
    private readonly store: OutboxStore,
    private readonly send: (item: OutboxItem) => Promise<void>,
  ) {}

  async enqueue(item: OutboxItem): Promise<void> {
    await this.store.add(item);
  }

  /** Flush strictly in creation order; stop at the first failure and keep it. */
  async flush(): Promise<number> {
    const items = await this.store.all();
    let sent = 0;
    for (const item of items) {
      try {
        await this.send(item);
      } catch {
        break;
      }
      await this.store.remove(item.id);
      sent += 1;
    }
    return sent;
  }

  async pending(): Promise<OutboxItem[]> {
    return this.store.all();
  }
}

export interface IdentityRecord {
  publicKey: string;
  privateKey: string;
}

export async function saveIdentity(identity: IdentityRecord): Promise<void> {
  await new Promise<void>((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains("identity")) {
        request.result.createObjectStore("identity");
      }
    };
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("identity", "readwrite");
      tx.objectStore("identity").put(identity, "self");
      tx.oncomplete = () => {
        db.close();
        resolve();
      };
      tx.onerror = () => reject(tx.error);
    };
    request.onerror = () => reject(request.error);
  });
}

export async function loadIdentity(): Promise<IdentityRecord | null> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains("identity")) {
        request.result.createObjectStore("identity");
      }
    };
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("identity", "readonly");
      const get = tx.objectStore("identity").get("self");
      get.onsuccess = () => {
        db.close();
        resolve((get.result as IdentityRecord | undefined) ?? null);
      };
      get.onerror = () => reject(get.error);
    };
    request.onerror = () => reject(request.error);
  });
}
