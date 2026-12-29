"use client";

import type { Editor, JSONContent } from "@tiptap/react";
import { useProposalReview } from "@/components/settings/review-controls";
import { useEffect, useRef, useState } from "react";
import { emptyLens, Speaker, type Lens } from "./speaker";
import { Authorship } from "./authorship";
import { selectionRange } from "@/lib/span-origins";
import { PlanReview } from "./plan-review";
import { api } from "@/lib/api";
import type { Chapter } from "@/lib/api/book";
import { usePreviewCheck } from "@/lib/use-preview-check";
import { friendlyError } from "@/lib/errors";

const commands = {
  manual: "",
  copilot: "Suggest continuation",
  collaborative: "Ask about selection",
  director: "Draft from plan",
  revision: "Propose revision",
  brainstorming: "Explore ideas",
};
type Mode = keyof typeof commands;
type Span = { start: number; end: number };
type Anchor = Span & { revision: number };
type Reply = { status: string; error?: string; text: string; writable: boolean };
export type Options = {
  mode: Mode;
  checks?: boolean;
  protected?: Anchor;
  words?: Partial<Record<Mode, number>>;
  whole?: Partial<Record<Mode, boolean>>;
};
export type Writing = {
  chapterId: string;
  options: Options;
  change: (options: Options) => void;
  onApplied: (chapter: Chapter) => void;
};

// ProseMirror positions include structural tokens. Probe a transaction without dispatching it.
function locate(editor: Editor, serialize: (doc: JSONContent) => string, text: string, cursor: boolean): Span {
  const { from, to } = editor.state.selection;
  if (cursor && from !== to) throw Error("Click where you want to insert the continuation.");
  const quote = editor.state.doc.textBetween(from, to, "\n\n", "\n");
  if (!cursor && !quote.trim()) throw Error("Select a passage first.");
  const marker = "◇writing-anchor◇";
  const probe = serialize(editor.state.tr.insertText(marker, from, to).doc.toJSON());
  const offset = probe.indexOf(marker);
  if (offset < 0 || text.includes(marker) || probe.replace(marker, () => quote) !== text)
    throw Error("Choose a passage within saved text, away from formatting boundaries.");
  const start = Array.from(text.slice(0, offset)).length;
  return { start, end: start + Array.from(quote).length };
}

const control = "rounded-md border border-rule bg-paper px-2 py-1 disabled:opacity-50";
const action = control + " font-semibold text-gall hover:bg-wash";

export function ModeSwitcher({ editor, serialize, text, id, number, revision, ready,
  chapterId, options, change, onApplied }: Writing & {
  editor: Editor; serialize: (doc: JSONContent) => string; text: string;
  id: string; number: number; revision: number; ready: boolean;
}) {
  const base = `/projects/${id}/chapters/${number}/writing`;
  const { mode, protected: guard } = options;
  const [lens, setLens] = useState<Lens>();
  const [planned, setPlanned] = useState(false);
  const quick = mode !== "director" || !planned;
  const [instruction, setInstruction] = useState("");
  const [pending, setPending] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [reply, setReply] = useState<Reply>();
  const [anchor, setAnchor] = useState<Anchor>();
  const review = useProposalReview(id, chapterId, reply?.writable ? reply.text : undefined, anchor);
  const excerpt = useRef<HTMLTextAreaElement>(null);
  const original = useRef<HTMLTextAreaElement>(null);
  const generation = useRef(0);
  const ticket = useRef("");
  const thread = useRef("");
  const whole = options.whole?.[mode] ?? (mode === "brainstorming");
  const scope = whole ? "chapter" : mode === "director" || mode === "copilot" ? "cursor" : "selection";
  const words = options.words?.[mode] ?? 150;
  const stale = !ready || (guard && guard.revision !== revision) || (anchor && anchor.revision !== revision);

  useEffect(() => () => {
    generation.current++;
    if (ticket.current) void api.post(base + "/discard", { key: ticket.current }).catch(() => {});
    ticket.current = "";
  }, [base]);

  function resetPreview() {
    generation.current++;
    if (ticket.current) void api.post(base + "/discard", { key: ticket.current }).catch(() => {});
    ticket.current = "";
    thread.current = "";
    setAnchor(undefined);
    setReply(undefined);
    setPending(false);
    setProblem("");
  }

  function close() {
    resetPreview();
    setInstruction("");
  }

  usePreviewCheck(id, reply, async () => {
    const key = ticket.current;
    if (!key) return false;
    return (await api.post<{ current: boolean }>(base + "/status", { key })).current;
  }, () => {
    resetPreview();
    setProblem("This writing preview is out of date or unavailable. Request a new preview.");
  });

  async function enter(next: Mode) {
    setBusy(true);
    try {
      await api.post(base + "/enter", { mode: next, chapter_id: chapterId });
      if (editor.isDestroyed) return;
      close();
      setLens(undefined);
      setPlanned(false);
      change({ ...options, mode: next });
    } catch (error) { setProblem(friendlyError(error)); }
    finally { setBusy(false); }
  }

  async function start(rewrite = false) {
    let started = false;
    const seq = ++generation.current;
    setProblem("");
    try {
      const target = whole ? { start: 0, end: Array.from(text).length } : locate(editor, serialize, text, scope === "cursor");
      if (anchor && (target.start !== anchor.start || target.end !== anchor.end))
        throw Error("Return to the original selection or discard the discussion.");
      started = true;
      setAnchor({ ...target, revision });
      setPending(true);
      setReply(undefined);
      if (ticket.current) void api.post(base + "/discard", { key: ticket.current }).catch(() => {});
      ticket.current = "";
      const { key } = await api.post<{ key: string }>(base + "/start", {
        mode, chapter_id: chapterId, revision, scope, target, words, instruction, rewrite,
        perspective: lens, discussion: thread.current, protected: guard && { start: guard.start, end: guard.end },
      });
      if (seq !== generation.current) {
        await api.post(base + "/discard", { key });
        return;
      }
      ticket.current = key;
      while (seq === generation.current) {
        const result = await api.post<Reply>(base + "/result", { key });
        if (seq !== generation.current) return;
        if (result.status === "done") {
          if (mode === "collaborative" && !rewrite) {
            thread.current = (thread.current + "\nAuthor: " + instruction + "\nAgent: " + result.text).slice(-4000);
            setInstruction("");
          }
          setReply(result);
          setPending(false);
          return;
        }
        if (!["running", "queued"].includes(result.status)) throw Error(result.error || "Preview stopped.");
        await new Promise(resolve => setTimeout(resolve, 400));
      }
    } catch (error) {
      if (seq !== generation.current) return;
      if (started) close();
      setProblem(friendlyError(error));
    }
  }

  async function accept(partial = false) {
    setBusy(true);
    editor.setEditable(false, false);
    try {
      const saved = await api.post<Chapter>(base + "/accept", { key: ticket.current,
        excerpt: partial && excerpt.current ? selectionRange(excerpt.current) : undefined,
        original: partial && original.current ? selectionRange(original.current, anchor?.start) : undefined,
      });
      ticket.current = "";
      close();
      onApplied(saved);
    } catch (error) { setProblem(friendlyError(error)); }
    finally {
      if (!editor.isDestroyed) editor.setEditable(true, false);
      setBusy(false);
    }
  }

  return <fieldset disabled={busy} className="mb-3 space-y-2 rounded-lg bg-sheet p-3 text-[13px] text-body">
    <div className="flex flex-wrap items-center gap-3">
      <label>Writing mode <select className={control} value={mode} onChange={e => void enter(e.target.value as Mode)}>
        {Object.keys(commands).map(m => <option key={m} value={m}>{m[0].toUpperCase() + m.slice(1)}</option>)}
      </select></label>
      {mode === "manual" ? <label><input type="checkbox" checked={!!options.checks}
        onChange={e => change({ ...options, checks: e.target.checked })} /> Show continuity checks</label> :
        quick && <label>Target words <input className={control + " w-20"} type="number" min={10} max={2000}
          value={words || ""} disabled={pending} onChange={e => change({ ...options, words: { ...options.words, [mode]: Number(e.target.value) } })} /></label>}
      {quick && ["director", "revision", "brainstorming"].includes(mode) &&
        <label><input type="checkbox" disabled={!!anchor} checked={whole}
          onChange={e => change({ ...options, whole: { ...options.whole, [mode]: e.target.checked } })} /> Whole chapter</label>}
      {guard ? <button className={control} onClick={() => change({ ...options, protected: undefined })} disabled={!!anchor}>
        Clear protection ({guard.revision === revision ? `${guard.end - guard.start} characters` : "chapter changed"})</button> :
        mode === "revision" && <button className={control} disabled={!ready || !!anchor} onClick={() => {
          try {
            change({ ...options, protected: { ...locate(editor, serialize, text, false), revision } });
            setProblem("");
          } catch (error) { setProblem(friendlyError(error)); }
        }}>Protect selection</button>}
    </div>
    {!pending && !reply && <Authorship base={base} text={text} chapterId={chapterId} revision={revision}
      ready={ready} editor={editor} onApplied={onApplied} locked={!!guard} />}
    {mode === "director" && !pending && !reply && <PlanReview id={id} base={base} editor={editor} revision={revision}
      ready={ready} chapterId={chapterId} options={options} change={change} onApplied={onApplied} onActive={setPlanned} />}
    {quick && mode !== "manual" && <>
      <p>{mode === "brainstorming" ? "Temporary ideas only. Leaving this mode discards them." :
        mode === "director" ? "Uses the saved synopsis and beats from Plan." :
        scope === "cursor" ? "Place the cursor where new prose should begin." :
        whole ? "Review a replacement for the entire chapter." : "Select the passage you want to work on."}</p>
      {reply && <div aria-label="Writing preview" role="region" className="max-h-56 overflow-auto whitespace-pre-wrap rounded bg-paper p-3">{reply.text}</div>}
      {review.panel}
      {reply?.writable && anchor && <details className="space-y-2">
        <summary className="cursor-pointer font-semibold text-gall">Accept part of the preview</summary>
        <p>Highlight the proposed passage{anchor.end !== anchor.start ? " and the original text it replaces" : " to insert at the cursor"}.</p>
        {anchor.end !== anchor.start && <textarea className={control + " w-full"} readOnly ref={original} aria-label="Original passage"
          value={Array.from(text).slice(anchor.start, anchor.end).join("")} />}
        <textarea className={control + " w-full"} ref={excerpt} rows={5} readOnly aria-label="Proposed passage" value={reply.text} />
        <button className={action} disabled={stale || review.waiting} onClick={() => void accept(true)}>Accept selected text</button>
      </details>}
      {!pending && !reply && (mode === "collaborative" || mode === "copilot") && <>
        <label><input type="checkbox" checked={!!lens} onChange={e => {
          setInstruction("");
          setLens(e.target.checked ? emptyLens : undefined);
        }} /> Character perspective</label>
        {lens && <Speaker id={id} chapterId={chapterId} revision={revision} lens={lens} change={setLens} />}
      </>}
      {!lens && !pending && (!reply || (mode === "collaborative" && !reply.writable)) &&
        <textarea className={control + " w-full"} aria-label="Writing instructions" placeholder="Optional direction or question"
          rows={2} value={instruction} maxLength={2000} onChange={e => setInstruction(e.target.value)} />}
      <div className="flex flex-wrap items-center gap-2">
        {!pending && (!reply || (!lens && mode === "collaborative" && !reply.writable)) && <>
          <button className={action} disabled={stale || words < 10 || words > 2000 ||
            (!!lens && (!lens.event || !lens.speaker.trim() || !lens.listener.trim()))} onClick={() => void start()}>
            {lens ? mode === "copilot" ? "Suggest dialogue" : "Check dialogue" : commands[mode]}</button>
          {!lens && mode === "collaborative" && <button className={action} disabled={stale || words < 10 || words > 2000} onClick={() => void start(true)}>Propose rewrite</button>}
        </>}
        {reply?.writable && <button className={action} disabled={stale || review.waiting} onClick={() => void accept()}>Accept change</button>}
        {(pending || reply || anchor) && <button className={control} onClick={close}>{pending ? "Cancel preview" :
          mode === "brainstorming" ? "Discard ideas" : reply?.writable ? "Reject" : "Discard discussion"}</button>}
        {stale && <span role="status">{!ready ? "Waiting for save…" : "Chapter changed. Clear the old selection or preview."}</span>}
      </div>
    </>}
    {problem && <p role="alert">{problem}</p>}
  </fieldset>;
}
