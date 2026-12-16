/* Memory-only baselines. Only record digests and IDs are retained, never page text. */
(() => {
  class ChangesStore {
    constructor({maxEntries = 64, maxBytes = 2 * 1024 * 1024, ttl = 600000, now = () => Date.now()} = {}) {
      Object.assign(this, {maxEntries, maxBytes, ttl, now});
      this.entries = new Map();
      this.locks = new Map();
      this.running = new Set();
      this.pending = 0;
    }
    invalidateTab(tab) {
      for (const [key, value] of this.entries) if (value.tab === tab) this.entries.delete(key);
      for (const ticket of this.running) if (ticket.tab === tab) ticket.cancelled = true;
    }
    prune() {
      for (const [key, value] of this.entries) if (this.now() - value.used >= this.ttl) this.entries.delete(key);
      let bytes = [...this.entries.values()].reduce((n, v) => n + v.bytes, 0);
      while (this.entries.size > this.maxEntries || bytes > this.maxBytes) {
        const key = this.entries.keys().next().value;
        bytes -= this.entries.get(key).bytes;
        this.entries.delete(key);
      }
    }
    async read(key, tab, capture, request) {
      if (this.pending >= 128) throw new Error('READ_BUSY: too many pending reads');
      this.pending++;
      const before = this.locks.get(key) || Promise.resolve();
      const task = before.catch(() => {}).then(async () => {
        const ticket = {tab, cancelled: false};
        this.running.add(ticket);
        try {
          const snapshot = await capture(); // Any error leaves the baseline untouched.
          if (ticket.cancelled) throw new Error('TAB_NAVIGATED: retry the read');
          return await this.update(key, tab, snapshot, request, ticket);
        } finally { this.running.delete(ticket); }
      });
      this.locks.set(key, task);
      try { return await task; }
      finally { this.pending--; if (this.locks.get(key) === task) this.locks.delete(key); }
    }
    async update(key, tab, snapshot, request, ticket = {}) {
      this.prune();
      const old = this.entries.get(key);
      const ids = new Set();
      const records = snapshot.records;
      if (!Array.isArray(records) || records.length > 2000 || !snapshot.document_id) throw new Error('INVALID_READ: incomplete snapshot');
      const digests = new Map();
      for (const record of records) {
        if (!record.id || ids.has(record.id)) throw new Error('INVALID_READ: duplicate or missing ID');
        ids.add(record.id);
      }
      // Hash independent records together; serial WebCrypto round trips dominated warm reads.
      const pairs = await Promise.all(records.map(async record => {
        const bytes = new TextEncoder().encode(JSON.stringify(record));
        const digest = await crypto.subtle.digest('SHA-256', bytes);
        return [record.id, [...new Uint8Array(digest)].map(n => n.toString(16).padStart(2, '0')).join('')];
      }));
      for (const [id, digest] of pairs) digests.set(id, digest);
      let reset = !old ? 'baseline_unavailable' : null;
      if (old && (old.document !== snapshot.document_id || old.url !== snapshot.url || old.scope !== snapshot.scope)) reset = 'document_or_scope_changed';
      else if (old && (request.baseline_id !== old.id || request.version !== old.version)) reset = 'baseline_mismatch';
      const base = reset ? null : old;
      const additions = records.filter(r => !base?.digests.has(r.id));
      const edits = base ? records.filter(r => base.digests.has(r.id) && base.digests.get(r.id) !== digests.get(r.id)) : [];
      const removals = base ? [...base.digests.keys()].filter(id => !digests.has(id)).map(id => ({id})) : [];
      const oldPrevious = new Map();
      let previous = null;
      if (base) for (const id of base.digests.keys()) { oldPrevious.set(id, previous); previous = id; }
      const positions = [];
      previous = null;
      if (base) for (const record of records) {
        if (!base.digests.has(record.id) || oldPrevious.get(record.id) !== previous) positions.push({id: record.id, after_id: previous});
        previous = record.id;
      }
      const changed = !!(additions.length || edits.length || removals.length || positions.length);
      const id = base?.id || crypto.randomUUID();
      const version = base ? base.version + (changed ? 1 : 0) : 1;
      const entry = {tab, url: snapshot.url, scope: snapshot.scope, document: snapshot.document_id,
        id, version, digests, used: this.now()};
      // Include key/URL metadata in the retention budget as well as hashes.
      entry.bytes = new TextEncoder().encode(JSON.stringify([key, entry.url, entry.scope, [...digests]])).length;
      if (entry.bytes > this.maxBytes) throw new Error('READ_TOO_LARGE: baseline exceeds retention budget');
      if (ticket.cancelled) throw new Error('TAB_NAVIGATED: retry the read');
      this.entries.delete(key);
      this.entries.set(key, entry);
      this.prune();
      const result = {mode: 'changes', baseline_id: id, from_version: base?.version ?? null, version};
      if (!reset && !changed) return {...result, status: 'no_changes'};
      return {...result, status: reset ? 'reset' : 'changes', ...(reset ? {reset_reason: reset} : {}),
        ...(positions.length ? {positions} : {}), url: snapshot.url, scope: snapshot.scope, removals_mean: 'no_longer_observed', additions, edits, removals};
    }
  }
  globalThis.GhostChangesStore = ChangesStore;
})();
