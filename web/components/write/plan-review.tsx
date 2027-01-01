"use client";

import { useEffect, useState } from "react";
import type { Editor } from "@tiptap/react";
import { api } from "@/lib/api";
import type { Chapter } from "@/lib/api/book";
import { usePreviewCheck } from "@/lib/use-preview-check";
import { friendlyError } from "@/lib/errors";
import type { Writing } from "./mode-switcher";

type Unit = {
  id: string; text: string; words: number; checkpoint: boolean; requires: string[];
  entity: string; fact: string; expected: string;
};
type Plan = {
  title: string; depth: string; warnings: string; constraints: string; minor_spacing: boolean; units: Unit[];
};
type Review = {
  serial: number; history: (Plan & { revision: number })[]; seed?: Unit[];
  base: number; done: number; through: number; pending: string; stale: boolean;
  issues: { index: number; severity: string; confidence: string; blocking: boolean; message: string }[];
  evidence: string; allowed: string;
};
type Reply = { text: string; status: string; writable: boolean };
type Proposal = { key: string; unit?: number };
const field = "rounded border border-rule bg-paper px-2 py-1 min-w-0";
const btn = field + " font-semibold text-gall disabled:opacity-50 hover:bg-wash";
const blank = (id: string): Unit => ({
  id, text: "", words: 250, requires: [], checkpoint: false, entity: "", fact: "", expected: "",
});
function initial(review: Review): Plan {
  const last = review.history.at(-1);
  if (last) {
    const { title, depth, warnings, constraints, minor_spacing, units } = last;
    return { title, depth, warnings, constraints, minor_spacing, units };
  }
  return { title: "First outline", depth: "beat", warnings: "pause", constraints: "", minor_spacing: false,
    units: review.seed?.length ? review.seed : [blank("b1")] };
}

export function PlanReview({ id, base, revision, ready, chapterId, editor, options, change, onApplied, onActive }: Writing & {
  id: string; base: string; revision: number; ready: boolean; editor: Editor; onActive: (active: boolean) => void;
}) {
  const [review, setReview] = useState<Review>();
  const [plan, setPlan] = useState<Plan>();
  const [dirty, setDirty] = useState(false);
  const [compare, setCompare] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [proposal, setProposal] = useState<Proposal>();
  const [reply, setReply] = useState<Reply>();
  const guard = options.protected;
  const stale = !ready || (!!guard && guard.revision !== revision);
  const path = base + "/plan";

  useEffect(() => {
    if (!ready || dirty) return;
    let live = true;
    api.post<Review>(path, { action: "read", revision, chapter_id: chapterId }).then(data => {
      if (!live) return;
      setReview(data);
      setPlan(initial(data));
      onActive(!!data.serial);
      setProposal(current => current?.unit != null ? current : data.pending ? { key: data.pending } : undefined);
    }).catch(err => { if (live) setError(friendlyError(err)); });
    return () => { live = false; };
  }, [path, revision, chapterId, ready, onActive, dirty]);

  useEffect(() => {
    if (!proposal) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const data = await api.post<Reply>(base + "/result", { key: proposal?.key });
        if (!live) return;
        if (data.status === "done") setReply(data);
        else if (["queued", "running"].includes(data.status)) timer = setTimeout(poll, 500);
        else setError("Draft stopped. Discard the preview and review dependencies and permissions.");
      } catch (err) { if (live) setError(friendlyError(err)); }
    }
    void poll();
    return () => { live = false; clearTimeout(timer); };
  }, [proposal, base]);

  usePreviewCheck(id, reply, async () => {
    if (!proposal) return false;
    return (await api.post<{ current: boolean }>(base + "/status", { key: proposal.key })).current;
  }, () => {
    setReply(undefined);
    setError("Director preview is out of date or unavailable. Discard it and review the plan.");
  });

  function edit(patch: Partial<Plan>) {
    if (!plan) return;
    setPlan({ ...plan, ...patch });
    onActive(true);
    setDirty(true);
    setReason("");
  }
  function update(index: number, patch: Partial<Unit>) {
    edit({ units: plan?.units.map((unit, i) => i === index ? { ...unit, ...patch } : unit) });
  }
  function move(index: number, delta: number) {
    if (!plan) return;
    const units = [...plan.units];
    units.splice(index + delta, 0, ...units.splice(index, 1));
    edit({ units });
  }
  async function act(action: string, index?: number) {
    if (busy || !plan || !review) return;
    setBusy(true);
    setError("");
    const payload = { chapter_id: chapterId, revision, serial: review.serial, action,
      protected: guard && { start: guard.start, end: guard.end } };
    async function reload() {
      const data = await api.post<Review>(path, { chapter_id: chapterId, revision, action: "read" });
      setReview(data);
      onActive(!!data.serial);
      setProposal(data.pending ? { key: data.pending } : undefined);
      setReply(undefined);
      setReason("");
    }
    try {
      if (action === "accept" && proposal && reply?.writable) {
        editor.setEditable(false, false);
        const saved = await api.post<Chapter>(base + "/accept", { key: proposal.key });
        if (guard) change({ ...options, protected: { ...guard, revision: saved.revision ?? revision } });
        setProposal(undefined);
        setReply(undefined);
        onApplied(saved);
      } else if (action === "discard" && proposal) {
        if (proposal.unit != null) {
          void api.post(base + "/discard", { key: proposal.key }).catch(() => {});
          setProposal(undefined);
          setReply(undefined);
        } else {
          await api.post(path, { ...payload, action: "reset" });
          await reload();
        }
      } else if (action === "draft" || action === "regenerate") {
        const ticket = await api.post<Proposal>(path, { ...payload, unit: index == null ? undefined : plan.units[index] });
        if (action === "draft") await reload();
        else setProposal({ key: ticket.key, unit: index });
      } else if (action === "read") {
        const current = await api.post<Review>(path, payload);
        setReview(current);
        setPlan(initial(current));
        onActive(!!current.serial);
        setReason("");
        setProposal(current.pending ? { key: current.pending } : undefined);
        setDirty(false);
      } else {
        const data = await api.post<Review>(path, { ...payload, plan: action === "save" ? plan : undefined,
          exception: reason, evidence: review.evidence });
        setReview(data);
        setPlan(initial(data));
        setDirty(false);
        setReason("");
        onActive(true);
      }
    } catch (err) {
      setError(friendlyError(err));
      if (action === "draft" || action === "accept") await reload().catch(() => {});
    } finally {
      if (!editor.isDestroyed && action === "accept") editor.setEditable(true, false);
      setBusy(false);
    }
  }

  if (!review || !plan) return <p role="status">{error || (ready ? "Loading outline…" : "Waiting for save…")}</p>;
  const { done, serial, history, through, issues, evidence, allowed } = review;
  const complete = done >= plan.units.length;
  const conflict = !!evidence && evidence !== allowed;
  const selected = history[Number(compare) - 1];
  return <details open={!!serial || dirty || !!proposal} className="rounded-md border border-rule p-2">
    <summary className="cursor-pointer font-semibold text-gall">Director plan · {history.length ?
      `v${history.length} · ${done} of ${plan.units.length} accepted` : "Build an outline"}</summary>
    <fieldset disabled={busy} className="mt-3 space-y-3">
      {!!history.length && <div className="space-y-2">
        <label>Compare version <select className={field} value={compare} onChange={e => setCompare(e.target.value)}>
          <option value="">Choose an outline</option>
          {history.map((p, i) => <option key={i} value={i + 1}>v{i + 1} · {p.title} · revision {p.revision}</option>)}
        </select></label>
        {selected && <div className="rounded bg-paper p-2">
          <p>{selected.depth} · {selected.constraints}</p>
          {selected.units.map((u, i) => <p key={u.id}>{i + 1}. {u.text} · {u.words} words</p>)}
          <button className={btn} disabled={!!proposal} onClick={() => {
            const past = initial({ ...review, history: [selected] });
            const prefix = plan.units.slice(0, done);
            edit({ ...past, units: [...prefix, ...past.units.filter(u => !prefix.some(p => p.id === u.id))] });
          }}>Use remaining beats</button>
        </div>}
      </div>}
      <fieldset disabled={!!proposal} className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <input className={field} aria-label="Outline name" maxLength={100} value={plan.title} onChange={e => edit({ title: e.target.value })} />
          <label>Depth <select className={field} value={plan.depth} onChange={e => edit({ depth: e.target.value })}>
            <option value="scene">Scenes</option><option value="beat">Beats</option><option value="detailed">Detailed beats</option>
          </select></label>
        </div>
        <textarea aria-label="Plan constraints" className={field + " w-full"} maxLength={1200} value={plan.constraints}
          placeholder="Goals, motivations, style and consequences" onChange={e => edit({ constraints: e.target.value })} />
        <label>Unconfirmed warnings <select className={field} value={plan.warnings} onChange={e => edit({ warnings: e.target.value })}>
          <option value="pause">Pause for review</option><option value="flag">Flag and continue</option>
        </select></label>
        <label className="block"><input type="checkbox" checked={plan.minor_spacing} onChange={e => edit({ minor_spacing: e.target.checked })} /> Trim excess spacing with automatic draft permission</label>
        {plan.units.map((u, i) => i < done ? <p key={u.id}>✓ {u.text}</p> : <div key={u.id} className="space-y-2 rounded-md bg-paper p-2">
          <div className="flex flex-wrap items-center gap-2">
            <strong>#{i + 1} · {u.id}</strong>
            <label>Words <input className={field + " w-20"} type="number" min={10} max={2000} value={u.words || ""}
              onChange={e => update(i, { words: Number(e.target.value) })} /></label>
            <button className={btn} disabled={i === done} aria-label={`Move beat ${i + 1} up`} onClick={() => move(i, -1)}>↑</button>
            <button className={btn} disabled={i === plan.units.length - 1} aria-label={`Move beat ${i + 1} down`} onClick={() => move(i, 1)}>↓</button>
            <button className={btn} disabled={plan.units.length === 1} onClick={() => edit({ units: plan.units.filter(x => x !== u) })}>Reject beat</button>
            <button className={btn} disabled={stale || !u.text.trim()} onClick={() => void act("regenerate", i)}>Regenerate</button>
          </div>
          <textarea aria-label={`Beat ${i + 1}`} className={field + " w-full"} maxLength={1200} value={u.text} onChange={e => update(i, { text: e.target.value })} />
          <label><input type="checkbox" checked={u.checkpoint} onChange={e => update(i, { checkpoint: e.target.checked })} /> Approve separately before this beat</label>
          <details open={!!u.requires.length || !!u.entity}>
            <summary className="cursor-pointer text-gall">Prerequisites and Codex facts</summary>
            <div className="flex flex-wrap gap-2 py-2">
              {plan.units.filter(x => x !== u).map(x => <label key={x.id}><input type="checkbox" checked={u.requires.includes(x.id)}
                onChange={e => update(i, { requires: e.target.checked ? [...u.requires, x.id] : u.requires.filter(id => id !== x.id) })} /> Requires {x.id}</label>)}
              {u.requires.filter(id => !plan.units.some(x => x.id === id)).map(id =>
                <button className={btn} key={id} onClick={() => update(i, { requires: u.requires.filter(k => k !== id) })}>Remove missing {id}</button>)}
            </div>
            {(["entity", "fact", "expected"] as const).map(k => <input key={k} className={field + " w-1/3"} aria-label={`Beat ${i + 1} ${k}`}
              placeholder={k} value={u[k]} onChange={e => update(i, { [k]: e.target.value })} />)}
          </details>
        </div>)}
        <div className="flex flex-wrap gap-2">
          <button className={btn} disabled={plan.units.length >= 48} onClick={() => edit({ units: [...plan.units, blank("b" + Date.now())] })}>Add beat</button>
          <button className={btn} disabled={stale || (!dirty && !!serial && !review.stale) || plan.units.some(u => !u.text.trim())}
            onClick={() => void act("save")}>Save alternative</button>
          <button className={btn} disabled={!ready} onClick={() => void act("read")}>Reload saved plan</button>
        </div>
      </fieldset>
      {!!allowed && !evidence && <p role="alert">The previous conflict cleared. Approve this checkpoint again.</p>}
      {review.stale && <p role="alert">The manuscript changed. Save a fresh version and approve again.</p>}
      {dirty ? <p>Save to check dependencies and review this alternative.</p> : issues.map((item, i) =>
        <p key={i} className="border-l-2 border-gall pl-2">Beat {item.index + 1} · {item.severity} · {item.confidence} confidence · {item.blocking ? "Review" : "Flag"} — {item.message}</p>)}
      {error && <p role="alert">{error}</p>}
      {proposal ? <div className="space-y-2">
        {reply ? <div role="region" aria-label="Director preview" className="max-h-60 overflow-auto whitespace-pre-wrap bg-paper p-3">{reply.text}</div> :
          !error && <p role="status">Preparing preview…</p>}
        {reply?.writable && <button className={btn} disabled={stale || review.stale} onClick={() => void act("accept")}>Accept and append</button>}
        {reply && proposal.unit != null && <button className={btn} disabled={reply.text.length > 1200} onClick={() => {
          update(proposal.unit!, { text: reply.text });
          void act("discard");
        }}>Use suggested beat</button>}
        <button className={btn} onClick={() => void act("discard")}>Discard preview</button>
      </div> : !!serial && !dirty && !review.stale && !complete && <>
        {conflict && <textarea className={field + " w-full"} aria-label="Intentional exception" placeholder="Explain the exception for this beat or revise the plan"
          value={reason} maxLength={500} onChange={e => setReason(e.target.value)} />}
        <div className="flex flex-wrap items-center gap-2">
          <button className={btn} disabled={stale || (conflict && !reason.trim())} onClick={() => void act("approve")}>
            {conflict ? "Approve exception" : "Approve checkpoint"}</button>
          <button className={btn} disabled={stale || evidence !== allowed || through <= done} onClick={() => void act("draft")}>Draft next beat</button>
          <span>{through > done ? `Approved through beat ${through}` : "Awaiting approval"} · Appends after the chapter</span>
        </div>
      </>}
    </fieldset>
  </details>;
}
