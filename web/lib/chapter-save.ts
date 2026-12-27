import { ApiError } from "./api";
import { bookApi, guardFor, operationId, type Chapter, type ChapterPatch, type WriteGuard } from "./api/book";

type Change = ChapterPatch & { preserve_previous?: boolean };
type Request = Change & WriteGuard;
type Journal = { key: string; revision: number; patch: Change; stamp: string };
export type SaveView = {
  chapter?: Chapter;
  generation: number;
  state: "idle" | "pending" | "saving" | "saved" | "error";
  unsafe?: boolean;
  review?: Journal;
  message?: string;
};

// One queue per mounted chapter. Never rebase unacknowledged edits on a query refetch.
export class ChapterSave {
  private base?: Chapter;
  private queued: Change = {};
  private sending?: Request;
  private running?: Promise<WriteGuard>;
  private timer?: ReturnType<typeof setTimeout>;
  private failures = 0;
  private active = true;
  private writer = operationId();
  private view: SaveView = { generation: 0, state: "idle" };

  constructor(private project: string, private number: number,
              private render: (v: SaveView) => void, private acknowledge: (c: Chapter) => void) {}

  private show(delta: Partial<SaveView>) {
    this.view = { ...this.view, ...delta };
    this.render(this.view);
  }

  private prefix() { return `novelos:draft:v1:${this.project}:${this.base!.id}:`; }

  private record(): Journal {
    const patch: Partial<Request> = { ...this.sending, ...this.queued };
    if (this.sending?.edits && this.queued.edits) patch.edits = [...this.sending.edits, ...this.queued.edits];
    delete patch.chapter_id;
    delete patch.expected_revision;
    delete patch.operation_id;
    return { key: this.prefix() + this.writer, revision: this.base!.revision!, patch, stamp: operationId() };
  }

  private dirty() { return !!this.sending || Object.keys(this.queued).length > 0; }

  private persist() {
    const record = this.record();
    try {
      if (this.dirty()) localStorage.setItem(record.key, JSON.stringify(record));
      else localStorage.removeItem(record.key);
      if (this.view.unsafe) this.show({ unsafe: false });
    } catch { this.show({ unsafe: true }); }
    return record;
  }

  private recover() {
    try {
      for (const key of Object.keys(localStorage)) {
        if (!key.startsWith(this.prefix())) continue;
        const entry: Journal = JSON.parse(localStorage.getItem(key) ?? "null");
        if (!entry || entry.key !== key || !entry.patch) continue;
        // A tab can close between commit and receipt. If a newer server copy already
        // contains every pending field, recovering it must not create another revision.
        const saved = this.base!;
        if (saved.revision != null && saved.revision > entry.revision &&
            Object.entries(entry.patch).every(([k, value]) => k === "preserve_previous" || k === "edits" ||
              JSON.stringify(saved[k as keyof Chapter]) === JSON.stringify(value))) {
          if (JSON.parse(localStorage.getItem(key) ?? "null")?.stamp === entry.stamp)
            localStorage.removeItem(key);
          continue;
        }
        this.show({ review: entry });
        break;
      }
    } catch { this.show({ unsafe: true }); }
  }

  receive(c: Chapter) {
    if (this.view.review || this.dirty()) return;
    if (this.base?.id === c.id && (this.base.revision ?? -1) >= (c.revision ?? -1)) return;
    this.base = c;
    this.show({ chapter: c, generation: this.view.generation + 1, state: "idle" });
    this.recover();
  }

  private schedule(delay: number) {
    clearTimeout(this.timer);
    if (this.active) this.timer = setTimeout(this.background, delay);
  }

  queue = (patch: Change) => {
    if (!this.base || this.view.review) return;
    if (this.queued.edits && patch.edits) patch = { ...patch, edits: [...this.queued.edits, ...patch.edits] };
    this.queued = { ...this.queued, ...patch };
    this.persist();
    this.show({ state: "pending", chapter: { ...this.view.chapter!, ...patch } });
    this.schedule(2000);
  };

  private async drain(): Promise<WriteGuard> {
    while (this.dirty()) {
      const base = this.base!;
      this.sending ??= { ...this.queued, ...guardFor(base) };
      this.queued = {};
      this.show({ state: "saving" });
      const saved = await bookApi.updateChapter(this.project, this.number, this.sending);
      if (saved.id !== base.id || saved.revision !== base.revision! + 1) throw new Error("Invalid save acknowledgment");
      this.sending = undefined;
      this.failures = 0;
      this.base = saved;
      this.persist();
      this.show({ chapter: { ...saved, ...this.queued }, state: this.dirty() ? "pending" : "saved" });
      this.acknowledge(saved);
    }
    return guardFor(this.base);
  }

  flush = (): Promise<WriteGuard> => {
    clearTimeout(this.timer);
    if (this.view.review) return Promise.reject(new Error("Resolve the local draft first."));
    if (this.running) return this.running;
    this.running = this.drain().catch(async (error) => {
      this.show({ state: "error" });
      if (error instanceof ApiError && [404, 409].includes(error.status)) {
        const review = this.persist();
        this.show({ review, message: "Checking the saved copy…" });
        try {
          const latest = await bookApi.chapter(this.project, this.number);
          if (latest.id !== this.base!.id) throw new Error("Chapter moved");
          this.base = latest;
          this.show({ chapter: latest, message: undefined });
        } catch {
          this.show({ message: "Saved copy unavailable. Reopen this chapter from the manuscript." });
        }
      } else if (++this.failures <= 6 && this.dirty()) {
        this.schedule(Math.min(30000, 1000 * 2 ** (this.failures - 1)));
      }
      throw error;
    }).finally(() => { this.running = undefined; });
    return this.running;
  };

  background = () => { if (this.dirty() && !this.view.review) void this.flush().catch(() => {}); };

  resolve(useLocal: boolean) {
    const entry = this.view.review;
    if (!entry || this.view.message || !this.base) return;
    const own = entry.key === this.prefix() + this.writer;
    this.sending = undefined;
    this.queued = {};
    this.show({ review: undefined, state: "idle", generation: this.view.generation + 1, chapter: this.base });
    if (useLocal) this.queue({ ...entry.patch, preserve_previous: true });
    // A second tab may still be editing its own journal. Only consume the version reviewed.
    if (!useLocal || (!own && !this.view.unsafe)) {
      try {
        if (JSON.parse(localStorage.getItem(entry.key) ?? "null")?.stamp === entry.stamp)
          localStorage.removeItem(entry.key);
      } catch { this.show({ unsafe: true }); }
    }
    if (useLocal) {
      void this.flush().then(() => this.recover()).catch(() => {});
    } else this.recover();
  }

  mount = () => {
    this.active = true;
    const hidden = () => { if (document.visibilityState === "hidden") this.background(); };
    const warn = (e: BeforeUnloadEvent) => {
      if (this.view.unsafe && this.dirty()) { e.preventDefault(); e.returnValue = true; }
    };
    window.addEventListener("beforeunload", warn);
    window.addEventListener("pagehide", this.background);
    window.addEventListener("online", this.background);
    document.addEventListener("visibilitychange", hidden);
    return () => {
      this.active = false;
      clearTimeout(this.timer);
      this.background();
      window.removeEventListener("beforeunload", warn);
      window.removeEventListener("pagehide", this.background);
      window.removeEventListener("online", this.background);
      document.removeEventListener("visibilitychange", hidden);
    };
  };
}
