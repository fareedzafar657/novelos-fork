"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useState } from "react";
import { projectsApi, qk } from "@/lib/api";
import { reading, readingRoot, type Preview, type ReadingNote, type Shelf } from "@/lib/api/references";

const field = "rounded-lg border border-rule bg-sheet px-3 py-2 text-sm text-ink";
const button = "rounded-lg border border-rule px-3 py-2 font-semibold hover:bg-sheet disabled:opacity-50";
const row = "flex flex-wrap items-center gap-3";
type Submit = (action: string, fields?: object) => Promise<void>;

export function ReferenceShelf({ pid }: { pid: string }) {
  const [open, setOpen] = useState(false);
  return <section className="mt-5 rounded-2xl border border-rule p-4 text-sm text-body">
    <button type="button" className="font-semibold text-ink" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? "Close private references" : "Private fanfiction references"}
    </button>
    {open && <Works pid={pid} />}
  </section>;
}

function Works({ pid }: { pid: string }) {
  const [selected, select] = useState("");
  const list = useQuery({ queryKey: ["reading", pid], queryFn: () => reading.list(pid), gcTime: 0 });
  const project = useQuery({ queryKey: qk.project(pid), queryFn: () => projectsApi.get(pid) });
  const work = list.data?.find(w => w.id === selected);
  return <div className="mt-3 space-y-3">
    <p>Private notes for <strong>{project.data?.title}</strong>. Add a work in the{" "}
      <Link className="underline" href="/sources">Source inbox</Link> under Private reading → Fanfiction.
      Notes stay out of canon, writing prompts, Voice DNA and book exports.</p>
    {list.isPending && <p>Loading works…</p>}
    {list.error && <p role="alert">Could not load this book’s references.</p>}
    {list.data?.length === 0 && <p>No private works registered for this book.</p>}
    {!!list.data?.length && <select aria-label="Private work" className={field + " max-w-full"} value={selected}
      onChange={e => select(e.target.value)}>
      <option value="">Choose a work and edition</option>
      {list.data.map(w => <option key={w.id} value={w.id}>{w.title} · {w.edition} r{w.revision} · {w.id.slice(0, 6)}</option>)}
    </select>}
    {work && project.data && <Notebook key={work.id} pid={pid} title={project.data.title} path={readingRoot(pid) + "/" + work.id} />}
  </div>;
}

function Notebook({ pid, title, path }: { pid: string; title: string; path: string }) {
  const client = useQueryClient();
  const [data, set] = useState<Shelf>();
  const [query, search] = useState("");
  const [busy, wait] = useState(false);
  const [error, report] = useState("");
  const [editing, edit] = useState<string>();
  const [refresh, reload] = useState(0);
  const [checking, check] = useState(false);
  useEffect(() => {
    let live = true;
    reading.request(path, "open", 0).then(r => {
      if (live) {
        set(old => old?.revision === r.revision ? old : r);
        check(false);
      }
    }).catch(() => {
      if (live) {
        set(undefined);
        edit(undefined);
        check(false);
        report("Reopen this work to check its availability.");
      }
    });
    const invalidate = () => {
      if (document.hidden) {
        live = false;
        check(true);
      } else {
        reload(n => n + 1);
      }
    };
    document.addEventListener("visibilitychange", invalidate);
    return () => { live = false; document.removeEventListener("visibilitychange", invalidate); };
  }, [path, refresh]);

  const submit: Submit = async (action, fields = {}) => {
    if (!data || busy) return;
    wait(true);
    report("");
    try {
      const next = await reading.request(path, action, data.revision, fields);
      if (!document.hidden) set(next);
      if (action !== "search" && action !== "analyze") {
        search("");
        edit(undefined);
        void client.invalidateQueries({ queryKey: ["p", pid, "story"] });
      }
    } catch (e) {
      report(String(e));
      if (e instanceof Error && "status" in e && (e.status === 409 || e.status === 404)) {
        set(undefined);
        edit(undefined);
      }
    } finally { wait(false); }
  };

  return <>
    {error && <p role="alert" className="text-fail">{error}</p>}
    {!data && <button className={button} onClick={() => { report(""); reload(n => n + 1); }}>Reload work</button>}
    {checking && <p>Checking reading access…</p>}
    {data && <fieldset hidden={checking} disabled={busy || checking} className="min-w-0 space-y-4">
      <form key={data.revision} className="space-y-2 rounded-xl bg-sheet p-3" onSubmit={e => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const permissions = { cutoff: Number(f.get("limit")), analysis: f.has("analysis"), transfer: f.has("transfer") };
        if ((permissions.cutoff < data.cutoff || (data.transfer && !permissions.transfer)) &&
            !confirm("Withdraw linked proposals that will lose access? Your manuscript stays unchanged.")) return;
        void submit("settings", { permissions });
      }}>
        <div className={row}>
          <label>Read through chapter <input className={field + " w-24"} name="limit" type="number" required min={1}
            max={1000000} defaultValue={data.cutoff} /></label>
          <label><input type="checkbox" name="analysis" defaultChecked={data.analysis} /> Local note analysis</label>
          <label><input type="checkbox" name="transfer" defaultChecked={data.transfer} /> Allow idea proposals</label>
          <button className={button}>Save access</button>
        </div>
        <p>Only bookmarks and notes through chapter {data.cutoff} are visible. Analysis summarizes your annotations locally.
          No source files are opened or sent to a model.</p>
      </form>
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(16rem,1fr)_2fr]">
        <NoteForm key={data.revision + ":" + (editing ?? "")} limit={data.cutoff}
          item={data.notes.find(n => n.id === editing)}
          cancel={() => edit(undefined)} submit={submit} />
        <div className="min-w-0 space-y-3">
          <form className={row} onSubmit={e => { e.preventDefault(); void submit("search", { query }); }}>
            <input className={field + " min-w-0 flex-1"} aria-label="Search private notes" placeholder="Search notes, tags or locations"
              maxLength={600} value={query} onChange={e => search(e.target.value)} />
            <button className={button}>Search notes</button>
            {data.analysis && <button type="button" className={button} onClick={() => void submit("analyze", { query })}>Analyze matches</button>}
          </form>
          {data.summary && <div className="rounded-xl border border-rule p-3" role="status">
            <strong>Notes only · Chapters represented: {data.summary.chapters.length}</strong>
            <p>{Object.entries(data.summary.counts).map(([k, v]) => k + " " + v).join(" · ")}</p>
            <p>{data.summary.tags.map(([k, v]) => "#" + k + " (" + v + ")").join(" · ")}</p>
          </div>}
          {!data.notes.length && <p>No notes match within the current reading limit.</p>}
          {data.notes.map(n => <article className="space-y-2 border-t border-rule py-3 [overflow-wrap:anywhere]" key={n.id}>
            <p className="font-semibold text-ink">Ch {n.chapter} · {n.locator} · {n.kind}</p>
            <p className="whitespace-pre-wrap">{n.text}</p>
            {n.proposal && <p className="text-xs text-muted">Note ID · {n.id}</p>}
            <p className="text-muted">{n.tags.map(t => "#" + t).join("  ")}</p>
            <div className={row}>
              <button className="underline" onClick={() => edit(n.id)}>Edit note</button>
              <button className="underline" onClick={() => {
                if (confirm("Delete this note and withdraw any linked proposal?")) void submit("delete", { id: n.id });
              }}>Delete note</button>
              {n.proposal && <>
                <Link className="underline" href={`/p/${pid}/memory`}>View in Story Review</Link>
                <button className={button} onClick={() => void submit("withdraw", { id: n.id })}>Withdraw proposal</button>
              </>}
            </div>
            {data.transfer && !n.proposal && <Transfer key={data.revision} path={path} title={title} revision={data.revision}
              id={n.id} submit={submit} />}
          </article>)}
        </div>
      </div>
    </fieldset>}
  </>;
}

function NoteForm({ limit, item, cancel, submit }: { limit: number; item?: ReadingNote; cancel: () => void; submit: Submit }) {
  return <form className="grid gap-2" onSubmit={e => {
    e.preventDefault();
    if (item?.proposal && !confirm("Editing this note withdraws its linked proposal. Continue?")) return;
    const f = new FormData(e.currentTarget);
    void submit("save", { id: item?.id, note: {
      chapter: Number(f.get("chapter")), locator: f.get("location"), kind: f.get("kind"), text: f.get("text"),
      tags: String(f.get("tags")).split(",").map(t => t.trim()).filter(Boolean),
    } });
  }}>
    <strong>{item ? "Edit reading note" : "New note or bookmark"}</strong>
    <label>Reference chapter <input className={field + " w-24"} type="number" required name="chapter" min={1} max={limit} defaultValue={item?.chapter ?? limit} /></label>
    <input className={field} name="location" aria-label="Location in chapter" placeholder="Page, scene or paragraph" required maxLength={160} defaultValue={item?.locator} />
    <select className={field} name="kind" aria-label="Note type" defaultValue={item?.kind ?? "observation"}>
      {["observation", "interpretation", "question", "bookmark"].map(kind => <option key={kind}>{kind}</option>)}
    </select>
    <textarea name="text" aria-label="Reading note" placeholder="Your own observation or question" className={field} rows={4} maxLength={600} defaultValue={item?.text} />
    <input className={field} name="tags" aria-label="Note tags" placeholder="Tags, comma separated" defaultValue={item?.tags.join(", ")} />
    <div className={row}><button className={button}>Save note</button>
      {item && <button type="button" onClick={cancel}>Cancel edit</button>}</div>
  </form>;
}

function Transfer({ path, revision, id, title, submit }: {
  path: string; revision: number; id: string; title: string; submit: Submit;
}) {
  const [preview, show] = useState<Preview>();
  const [error, report] = useState("");
  const [busy, wait] = useState(false);
  return <details>
    <summary className="cursor-pointer font-semibold">Adapt an idea</summary>
    {error && <p role="alert">{error}</p>}
    {preview ? <div className="mt-2 space-y-2">
      <p>Pending idea for {title} · {preview.idea.branch} · from story time {preview.idea.time}</p>
      <p>{preview.idea.content}</p>
      <p>Only your adaptation and a private origin identifier enter Story Review. This cannot become a fact.</p>
      <div className={row}>
        <button className={button} onClick={() => void submit("transfer", { id, idea: preview.idea, confirmation: preview.confirmation })}>
          Approve proposal</button>
        <button onClick={() => show(undefined)}>Discard preview</button>
      </div>
    </div> : <form className="mt-2 grid gap-2" onSubmit={async e => {
      e.preventDefault();
      const f = new FormData(e.currentTarget);
      wait(true);
      report("");
      try {
        show(await reading.preview(path, revision, id, { content: String(f.get("idea")), branch: String(f.get("branch")), time: Number(f.get("time")) }));
      } catch (e) { report(String(e)); } finally { wait(false); }
    }}>
      <textarea name="idea" className={field} aria-label="Abstract idea" placeholder="Describe an original adaptation in your own words" required minLength={10} maxLength={280} />
      <label>Story branch <input name="branch" className={field} defaultValue="main" maxLength={160} required /></label>
      <label>Known from story time <input name="time" className={field} type="number" min={0} max={1000000} required defaultValue={0} /></label>
      <button disabled={busy} className={button}>Preview proposal</button>
    </form>}
  </details>;
}
