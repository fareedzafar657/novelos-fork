"use client";

import { useEffect, useState } from "react";
import type { Editor } from "@tiptap/react";
import { api } from "@/lib/api";
import type { Chapter } from "@/lib/api/book";
import { friendlyError } from "@/lib/errors";

const defaults = { human: 1, "ai-assisted": 0.25, "ai-generated": 0, mixed: 0, external: 0, unknown: 0 };
type Origin = keyof typeof defaults;
type Span = { start: number; end: number };
type Report = {
  chapter_id: string; revisions: Record<string, number>; weighted: number; words: Record<Origin, number>;
  spans: (Span & { origin: Origin; source: string; eligible: boolean; weight: number })[];
  paragraph: Span[]; scene: Span[];
};
const field = "rounded-md border border-rule bg-paper px-2 py-1";
const button = field + " font-semibold text-gall hover:bg-wash disabled:opacity-50";

export function Authorship({ base, text, chapterId, revision, ready, editor, onApplied, locked }: {
  base: string; text: string; chapterId: string; revision: number; ready: boolean; editor: Editor;
  onApplied: (ch: Chapter) => void; locked: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [report, setReport] = useState<Report>();
  const [scope, setScope] = useState<"paragraph" | "scene" | "chapter" | "manuscript">("chapter");
  const [index, setIndex] = useState(0);
  const [origin, setOrigin] = useState<Origin>("unknown");
  const [weight, setWeight] = useState(0);
  const [eligible, setEligible] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const excluded = origin === "external" || origin === "unknown";
  const url = base + "/origins";
  useEffect(() => {
    if (!open || !ready) return;
    let active = true;
    api.get<Report>(url).then(result => {
      if (active) setReport(result);
    }).catch(err => { if (active) setError(friendlyError(err)); });
    return () => { active = false; };
  }, [open, ready, revision, url]);

  async function apply(receipt?: string) {
    if (!report || !ready || busy) return;
    setBusy(true);
    editor.setEditable(false, false);
    try {
      const saved = receipt ? await api.post<Chapter>(base + "/undo", { receipt, chapter_id: chapterId, revision }) :
        await api.post<Chapter>(url, { scope, index, origin, weight, eligible,
          revisions: scope === "manuscript" ? report.revisions : { [chapterId]: revision } });
      onApplied(saved);
      setOpen(false);
    } catch (err) { setError(friendlyError(err)); }
    finally {
      if (!editor.isDestroyed) editor.setEditable(true, false);
      setBusy(false);
    }
  }
  const current = ready && report?.chapter_id === chapterId && report.revisions[chapterId] === revision;
  const parts = scope === "scene" || scope === "paragraph" ? report?.[scope] : undefined;
  const chars = open && current ? Array.from(text) : [];
  return <div>
    <button className={button} aria-expanded={open} onClick={() => {
      setReport(undefined);
      setError("");
      setConfirm(false);
      setOpen(!open);
    }}>Authorship</button>
    {open && <div className="mt-2 space-y-3">
      {error && <p role="alert">{error}</p>}
      {!current ? <p role="status">{!ready ? "Waiting for save…" : report ? "Chapter changed. Reopen this chapter." : "Reading contributions…"}</p> :
        <fieldset disabled={busy} className="space-y-2">
          <p className="font-semibold">{report.weighted} weighted words · {Object.entries(report.words)
            .filter(([, count]) => count > 0).map(([key, count]) => `${key} ${+count.toFixed(2)}`).join(" · ")}</p>
          <ol className="max-h-48 divide-y divide-rule overflow-auto rounded bg-paper px-2">
            {report.spans.map(r => <li key={r.start} className="py-2">
              <strong>{r.origin}</strong> · {r.start}–{r.end} · {r.eligible ? `${r.weight * 100}% weight` : "excluded"}
              <p className="truncate">{chars.slice(r.start, Math.min(r.end, r.start + 120)).join("")}</p>
              {r.source.startsWith("proposal:") && <button className={button} disabled={locked}
                onClick={() => void apply(r.source)}>Undo accepted edit</button>}
            </li>)}
          </ol>
          <div className="flex flex-wrap gap-2">
            <label>Classify <select className={field} value={scope} onChange={e => {
              setScope(e.target.value as typeof scope); setIndex(0); setConfirm(false);
            }}>
              {["paragraph", "scene", "chapter", "manuscript"].map(s => <option key={s}>{s}</option>)}
            </select></label>
            {parts && <select className={field + " max-w-full"} aria-label="Passage" value={index} onChange={e => setIndex(Number(e.target.value))}>
              {parts.map((r, i) => <option key={i} value={i}>{i + 1}. {chars.slice(r.start, Math.min(r.end, r.start + 55)).join("")}</option>)}
            </select>}
            <label>Origin <select aria-label="Origin" className={field} value={origin} onChange={e => {
              const kind = e.target.value as Origin;
              setOrigin(kind); setWeight(defaults[kind]); setEligible(defaults[kind] > 0);
            }}>
              {Object.keys(defaults).map(key => <option key={key}>{key}</option>)}
            </select></label>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <label><input type="checkbox" disabled={excluded} checked={eligible} onChange={e => setEligible(e.target.checked)} /> Eligible for Voice DNA</label>
            <label>Weight % <input type="number" className={field + " w-20"} min={0} max={100} disabled={excluded}
              value={Math.round(weight * 100)} onChange={e => setWeight(Number(e.target.value) / 100)} /></label>
          </div>
          <p>Unknown and external passages are excluded. Classification replaces the selected range’s labels and saves a snapshot.</p>
          {scope === "manuscript" && <label className="block"><input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)} /> Apply to all {Object.keys(report.revisions).length} chapters</label>}
          <button className={button} disabled={weight < 0 || weight > 1 || (parts && !parts.length) || (scope === "manuscript" && !confirm)}
            onClick={() => void apply()}>Save classification</button>
        </fieldset>}
    </div>}
  </div>;
}
