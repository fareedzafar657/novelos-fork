"use client";

import { usePreviewCheck } from "@/lib/use-preview-check";
import { useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api";
import { evidenceApi, type EvidencePack, type Inquiry, type Issue, type SelectionRef } from "@/lib/api/evidence";
import { CanonSupport, SupportLabel } from "./canon-support";

const field = "rounded-lg border border-rule bg-sheet px-2 py-1.5 text-sm text-ink";
const button = "rounded-lg border border-rule px-3 py-1.5 font-semibold hover:bg-sheet disabled:opacity-50";
const tabs = ["Canon", "Fanon", "Story", "Missing sources"];
type Ruling = NonNullable<Issue["decision"]>;

function Finding({ issue, submit, busy }: { issue: Issue; submit: (value: Ruling) => void; busy: boolean }) {
  const [scope, setScope] = useState<Ruling["scope"]>(issue.decision?.scope ?? "passage");
  const [reason, setReason] = useState("");
  return (
    <article className="my-3 rounded-xl border border-rule bg-sheet p-3">
      <strong>{issue.kind} · {issue.severity}</strong>
      <p>Confidence · {issue.confidence}</p>
      <p className="my-2">{issue.reason}</p>
      {issue.spans?.map((s, i) => <blockquote key={i}>Ch {s.chapter} · {s.quote}</blockquote>)}
      <p>{issue.suggestion}</p>
      {issue.decision && <p className="mt-2 font-semibold">
        {{ exception: "Allowed by exception", dismiss: "Dismissed", appeal: "Appeal pending", revoke: "Revoked" }[issue.decision.action]}
        {" · "}{issue.decision.scope} · {issue.decision.reason}</p>}
      {issue.confirmation && <details className="mt-2">
        <summary className="cursor-pointer font-semibold">Review decision</summary>
        {issue.history.map((d, i) => <p key={i}>{d.scope} · {d.action} · {d.reason}</p>)}
        <select aria-label="Decision scope" className={field} value={scope} onChange={e => setScope(e.target.value as Ruling["scope"])}>
          {["passage", "scene", "chapter", "book"].map(s => <option key={s}>{s}</option>)}
        </select>
        <textarea className={field + " my-2 w-full"} placeholder="Reason for this decision" aria-label="Decision reason"
          maxLength={600} value={reason} onChange={e => setReason(e.target.value)} />
        <div className="flex flex-wrap gap-1">
          {(["dismiss", "exception", "appeal", "revoke"] as const).map(action =>
            <button type="button" className={button} disabled={busy || !reason.trim()} key={action}
              onClick={() => submit({ action, scope, reason })}>{action}</button>)}
        </div>
      </details>}
    </article>
  );
}

type Props = {
  initialQuestion?: string; initialChapter?: number;
  id: string; anchor?: SelectionRef; stale?: boolean; close?: () => void;
  mark?: (enabled: boolean) => void;
};

export function EvidenceDrawer(props: Props) {
  return <BookEvidence key={props.id} {...props} />;
}

function BookEvidence({ id, initialQuestion, initialChapter, anchor, stale, close, mark }: Props) {
  const [question, setQuestion] = useState(initialQuestion ?? anchor?.quote.slice(0, 600) ?? "");
  const [candidate, setCandidate] = useState("");
  const [chapter, setChapter] = useState(initialChapter?.toString() ?? "");
  const [branch, setBranch] = useState("main");
  const [perspective, setPerspective] = useState("narrator");
  const [answer, setAnswer] = useState<{ pack: EvidencePack; inquiry: Inquiry }>();
  const [tab, setTab] = useState(tabs[0]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [highlight, setHighlight] = useState(true);
  const pack = answer?.pack;
  const queryInput = useRef<HTMLInputElement>(null);
  const citations = useRef(new Map<string, HTMLDetailsElement>());
  const request = useRef(0);
  function invalidate() {
    request.current++;
    setAnswer(undefined);
    setBusy(false);
    setError("");
  }
  usePreviewCheck(id, !stale && answer, async () => {
    if (!answer?.pack.snapshot) return false;
    const result = await evidenceApi.status(id, answer.inquiry);
    return result.snapshot === answer.pack.snapshot;
  }, unavailable => {
    invalidate();
    setError(unavailable
      ? "Could not verify this evidence. Check evidence again before using it."
      : "Evidence changed. The old results are hidden. Check evidence again.");
  });
  useEffect(() => { if (anchor) queryInput.current?.focus({ preventScroll: true }); }, [anchor]);
  useEffect(() => {
    mark?.(!!pack?.findings.some(f => !f.decision || f.decision.action === "appeal") && highlight && !stale);
  }, [mark, pack, highlight, stale]);

  async function run(inquiry: Inquiry, issue?: Issue, decision?: Ruling, confirmation?: string) {
    if (busy) return;
    const token = ++request.current;
    setBusy(true);
    setError("");
    if (!issue) setAnswer(undefined);
    try {
      const result = confirmation ? await evidenceApi.generate(id, inquiry, confirmation)
        : issue && decision ? await evidenceApi.review(id, inquiry, issue, decision) : await evidenceApi.ask(id, inquiry);
      if (token !== request.current) return;
      setAnswer({ pack: result, inquiry });
      if (!issue) setTab(result.sufficiency.decision === "supported" ? "Canon" : result.cards[0]?.view ?? tabs[3]);
    } catch (e) {
      if (token !== request.current) return;
      setAnswer(undefined);
      if (confirmation && e instanceof ApiError && e.status === 422) {
        // A rejected draft never becomes evidence. Recheck the current book
        // and permissions without dispatching another generation request.
        try {
          const fresh = await evidenceApi.ask(id, inquiry);
          if (token !== request.current) return;
          setAnswer({ pack: fresh, inquiry });
          setTab(fresh.sufficiency.decision === "supported" ? "Canon" : tabs[3]);
          setError("Model draft withheld. Showing the latest evidence check.");
        } catch (refreshError) {
          if (token === request.current) setError(String(refreshError));
        }
      } else setError(String(e));
    } finally { if (token === request.current) setBusy(false); }
  }

  return (
    <aside aria-label="Evidence review" onKeyDown={e => { if (e.key === "Escape" && close) { e.stopPropagation(); close(); } }}
      className="rounded-2xl border border-rule bg-sheet p-4 text-[13px] leading-relaxed text-body [overflow-wrap:anywhere]">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-semibold text-ink">Book evidence</h3>
        {close && <button type="button" className={button} onClick={close}>Return to text</button>}
      </div>
      {anchor && <blockquote className="my-2 max-h-24 overflow-auto italic">{anchor.quote}</blockquote>}
      {stale ? <p role="alert">The chapter changed. Close this review and select the saved text again.</p> : <>
        <form className="mt-3" onChange={e => {
          if (!(e.target instanceof HTMLInputElement && e.target.type === "checkbox")) invalidate();
        }} onSubmit={e => {
          e.preventDefault();
          void run({ query: question, anchor, candidate: candidate.trim() || undefined, chapter: chapter ? Number(chapter) : undefined, branch, perspective });
        }}>
          <div className="flex gap-2">
            <input ref={queryInput} aria-label="Evidence question" placeholder="Search saved evidence" className={field + " min-w-0 flex-1"}
              required maxLength={600} value={question} onChange={e => setQuestion(e.target.value)} />
            <button type="submit" className={button} disabled={!question.trim()} aria-disabled={busy}>{busy ? "Checking…" : "Check evidence"}</button>
          </div>
          {!anchor && <details className="mt-2">
            <summary className="cursor-pointer">Compare an unaccepted passage</summary>
            <textarea className={field + " w-full"} aria-label="Candidate passage" maxLength={600} value={candidate}
              placeholder="Paste a short proposal to check without saving or approving it." onChange={e => setCandidate(e.target.value)} />
          </details>}
          <details className="mt-2">
            <summary className="cursor-pointer">Story scope and display</summary>
            <div className="my-2 grid gap-2">
              <label>Chapter cutoff <input className={field + " w-24"} type="number" min={0} value={chapter}
                onChange={e => setChapter(e.target.value)} /></label>
              <label>Branch <input className={field} required maxLength={160} value={branch} onChange={e => setBranch(e.target.value)} /></label>
              <label>Perspective <input className={field} required maxLength={160} value={perspective} onChange={e => setPerspective(e.target.value)} /></label>
              {mark && <label><input type="checkbox" checked={highlight} onChange={e => setHighlight(e.target.checked)} /> Highlight findings</label>}
            </div>
            A cutoff or character perspective restricts results to story evidence. Search again after changing scope.
          </details>
        </form>
        {error && <p role="alert" className="text-fail">{error}</p>}
        {answer && pack && <>
          <p className="my-2 text-muted">{pack.scope} · {answer.inquiry.branch} · {answer.inquiry.perspective} · {answer.inquiry.chapter ?? "default"} · “{answer.inquiry.query}”</p>
          {answer.inquiry.candidate && <blockquote>Candidate only · {answer.inquiry.candidate}</blockquote>}
          {pack.rules.map((rule, i) => <p key={i}><strong>Binding rule</strong> · {rule}</p>)}
          {pack.cited_answer && pack.sufficiency.decision === "supported" ?
            <section aria-label="Cited answer" className="my-3 space-y-2 rounded-lg border border-rule bg-paper p-3">
              <p role="status" className="font-semibold text-ink">Answer · {pack.cited_answer.answer}</p>
              <p>{pack.cited_answer.method === "model" ? "Local model answer checked against selected records" : "From selected canon records"}</p>
              {tab === "Canon" && <ol className="space-y-2">
                {pack.cited_answer.steps.map((step, i) => <li key={step.fact}>
                  {i + 1}. {step.subject} · {step.attribute} · {step.value}{" "}
                  <button type="button" className="underline" onClick={() => {
                    const details = citations.current.get(step.claim);
                    if (details) {
                      details.open = true;
                      details.querySelector("summary")?.focus();
                    }
                  }}>{step.locator}</button>
                </li>)}
              </ol>}
              {pack.generation && pack.cited_answer.method === "record" &&
                <button type="button" disabled={busy} className={button} onClick={() => {
                  if (pack.generation && confirm("Send this question and the listed facts to local Ollama model " +
                    pack.generation.model + " for a citation-checked answer?"))
                    void run(answer.inquiry, undefined, undefined, pack.generation.confirmation);
                }}>Generate with {pack.generation.model}</button>}
            </section> : <CanonSupport result={pack.sufficiency} />}
          {pack.ambiguity.length > 0 && <p>Which did you mean? {pack.ambiguity.join(" or ")}</p>}
          {pack.findings.map(f => <Finding key={f.id + f.confirmation} issue={f} busy={busy} submit={d => void run(answer.inquiry, f, d)} />)}
          <div className="my-3 flex flex-wrap gap-1">
            {tabs.map(t => <button type="button" key={t} aria-pressed={t === tab} className={button + " aria-pressed:bg-ink aria-pressed:text-sheet"}
              onClick={() => setTab(t)}>{t} {t === tabs[3] ? pack.gaps.length : pack.cards.filter(c => c.view === t).length}</button>)}
          </div>
          {tab === tabs[3] && (pack.gaps.length ? pack.gaps.map(g => <p key={g}>{g}</p>) : <p>No reported gaps.</p>)}
          {tab !== tabs[3] && !pack.cards.some(c => c.view === tab) && <p>No matching {tab.toLowerCase()} evidence.</p>}
          {pack.cards.filter(c => c.view === tab).map(c =>
            <article key={c.id} className="border-t border-rule py-3">
              <strong className="text-ink">{c.title} · {c.status === "verified" ? "verified source claim" : c.status}</strong>
              {c.view === "Canon" && <SupportLabel result={pack.sufficiency} id={c.id} />}
              <p>{c.value}</p><p className="text-muted">{c.reason}</p>
              <div className="grid gap-2 [grid-template-columns:repeat(auto-fit,minmax(min(100%,15rem),1fr))]">
                {c.citations.map((s, i) =>
                  <details key={i} className="mt-2 rounded-lg border border-rule p-2" ref={node => {
                    if (c.view !== "Canon" || !s.selected || !s.id) return;
                    if (node) citations.current.set(s.id, node);
                    else citations.current.delete(s.id);
                  }}>
                    <summary className="cursor-pointer font-medium">{s.locator}</summary>
                    {s.superseded && <p>Earlier account superseded in this release</p>}
                    {s.selected && <p>Selected for this fact</p>}
                    {s.family && <p>{s.family} · {s.basis} · rank {s.rank} · quality {s.quality}%</p>}
                    {s.origin && <p>Origin {s.origin.slice(0, 10)} · {s.copied_from ? "copy" : s.direct ? "direct" : "indirect"}</p>}
                    {s.unseen && <p>Unseen source · {s.unseen}</p>}
                    {s.box && <p>Region · {JSON.stringify(s.box)}</p>}
                    <p>{s.value}</p>
                    <blockquote className="whitespace-pre-wrap italic">{s.preview || "No retained preview available."}</blockquote>
                  </details>)}
              </div>
            </article>)}
        </>}
      </>}
    </aside>
  );
}
