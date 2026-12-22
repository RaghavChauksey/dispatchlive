/** IndexedDB offline queue for rider GPS pings (deduped server-side by rider_id + seq). */

export interface QueuedPing {
  seq: number;
  lat: number;
  lng: number;
  accuracy_m?: number;
  speed_mps?: number;
  heading?: number;
  battery_pct?: number;
  recorded_at: string;
}

const DB_NAME = "dispatchlive_offline";
const STORE_PINGS = "pending_pings";

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_PINGS)) {
        db.createObjectStore(STORE_PINGS, { keyPath: "seq" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export async function enqueuePing(ping: QueuedPing): Promise<void> {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_PINGS, "readwrite");
    tx.objectStore(STORE_PINGS).put(ping);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function getPendingPings(limit = 100): Promise<QueuedPing[]> {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_PINGS, "readonly");
    const req = tx.objectStore(STORE_PINGS).getAll(undefined, limit);
    req.onsuccess = () => resolve((req.result as QueuedPing[]) || []);
    req.onerror = () => reject(req.error);
  });
}

export async function removePings(seqs: number[]): Promise<void> {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_PINGS, "readwrite");
    const store = tx.objectStore(STORE_PINGS);
    seqs.forEach((s) => store.delete(s));
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function countPendingPings(): Promise<number> {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_PINGS, "readonly");
    const req = tx.objectStore(STORE_PINGS).count();
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}
