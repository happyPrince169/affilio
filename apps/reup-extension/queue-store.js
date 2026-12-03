// Where the queue lives. Entries (small, listed often) and video files (large, read one at a
// time) are kept apart, so showing the queue never loads a video. IndexedDB in Chrome: it is
// shared by the service worker and the popup, and survives both; a Map in tests.

const DB = "affilio-reup";
const ENTRIES = "entries";
const FILES = "files";
const META = "meta";

export function memoryStore() {
  const entries = new Map();
  const files = new Map();
  const meta = new Map();
  return {
    async list() {
      return [...entries.values()].map((entry) => ({ ...entry }));
    },
    async get(id) {
      const entry = entries.get(id);
      return entry ? { ...entry } : null;
    },
    async put(entry) {
      entries.set(entry.id, { ...entry });
    },
    async patch(id, changes) {
      const entry = entries.get(id);
      if (!entry) return null;
      Object.assign(entry, changes);
      return { ...entry };
    },
    async remove(id) {
      entries.delete(id);
      files.delete(id);
    },
    async putFile(id, blob) {
      files.set(id, blob);
    },
    async getFile(id) {
      return files.get(id) ?? null;
    },
    async getMeta(key) {
      return meta.get(key) ?? null;
    },
    async setMeta(key, value) {
      meta.set(key, value);
    },
  };
}

const done = (request) =>
  new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
const finished = (tx) =>
  new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error ?? new DOMException("aborted", "AbortError"));
  });

export function idbStore(factory = globalThis.indexedDB) {
  let opening = null;
  const open = () => {
    opening ??= new Promise((resolve, reject) => {
      const request = factory.open(DB, 1);
      request.onupgradeneeded = () => {
        request.result.createObjectStore(ENTRIES, { keyPath: "id" });
        request.result.createObjectStore(FILES);
        request.result.createObjectStore(META);
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => {
        opening = null;
        reject(request.error);
      };
    });
    return opening;
  };
  const read = async (name, work) => {
    const db = await open();
    return done(work(db.transaction(name, "readonly").objectStore(name)));
  };
  const write = async (names, work) => {
    const db = await open();
    const tx = db.transaction(names, "readwrite");
    const result = await work(tx);
    await finished(tx);
    return result;
  };
  return {
    list: () => read(ENTRIES, (s) => s.getAll()),
    get: async (id) => (await read(ENTRIES, (s) => s.get(id))) ?? null,
    put: (entry) => write(ENTRIES, (tx) => void tx.objectStore(ENTRIES).put(entry)),
    patch: (id, changes) =>
      write(ENTRIES, async (tx) => {
        const store = tx.objectStore(ENTRIES);
        const entry = await done(store.get(id));
        if (!entry) return null;
        Object.assign(entry, changes);
        store.put(entry);
        return entry;
      }),
    remove: (id) =>
      write([ENTRIES, FILES], (tx) => {
        tx.objectStore(ENTRIES).delete(id);
        tx.objectStore(FILES).delete(id);
      }),
    putFile: (id, blob) => write(FILES, (tx) => void tx.objectStore(FILES).put(blob, id)),
    getFile: async (id) => (await read(FILES, (s) => s.get(id))) ?? null,
    getMeta: async (key) => (await read(META, (s) => s.get(key))) ?? null,
    setMeta: (key, value) => write(META, (tx) => void tx.objectStore(META).put(value, key)),
  };
}
