"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { story, type Story, type Assertion } from "@/lib/api/story";

const panel = "min-w-0 space-y-3 rounded-xl border border-rule bg-sheet p-4 text-sm text-body break-words";
const summary = "cursor-pointer font-semibold text-ink";
const field = "mt-1 block w-full rounded-md border border-rule bg-paper p-2 text-ink";
const row = "flex flex-wrap items-center gap-3";
const grid = "grid gap-3 sm:grid-cols-2";
type Send = (body: Record<string, unknown>) => void;
type Props = { data: Story; send: Send };

function Preferences({ data, send }: Props) {
  const settings = data.settings;
  return <details className={panel}>
    <summary className={summary}>Extraction and approval settings</summary>
    <form className="space-y-3" onSubmit={e => {
      e.preventDefault();
      const form = new FormData(e.currentTarget);
      send({ action: "settings", reason: "Author changed story settings", settings: {
        watch: String(form.get("watch")).split(",").map(v => v.trim()).filter(Boolean),
        automatic: form.getAll("automatic"), fallback: form.get("fallback"),
      } });
    }}>
      <label className="block">Watch phrases (comma separated)
        <input className={field} name="watch" defaultValue={settings.watch.join(", ")} />
      </label>
      <p>Save a chapter to capture matching lines of up to 600 characters. Leave blank to disable. No model call is made.</p>
      <p className="font-semibold">Approve automatically within existing permissions</p>
      <div className={row}>
        {["draft", "import", "reflection", "research", "passage"].map(n => <label key={n}>
          <input type="checkbox" name="automatic" value={n} defaultChecked={settings.automatic.includes(n)} /> {n}
        </label>)}
      </div>
      <label className="block">Unanswered questions
        <select className={field} name="fallback" defaultValue={settings.fallback}>
          <option value="ask">Ask the author</option><option value="abstain">Leave unanswered</option>
          <option value="assumption">Keep assumptions labelled for review</option>
        </select>
      </label>
      <Button type="submit" size="sm">Save extraction settings</Button>
    </form>
  </details>;
}

function EvidencePicker({ data, matches = [] }: { data: Story; matches?: number[] }) {
  const [choice, choose] = useState("");
  const source = data.sources[Number(choice.slice(2))];
  return <>
    <label className="block">Supporting evidence
      <select className={field} value={choice} name="evidence" onChange={e => choose(e.target.value)}>
        <option value="">No reference</option>
        {data.chapters.map(c => <option key={c.id} value={"c:" + c.id}>Ch {c.number} · {c.title} · r{c.revision}</option>)}
        {data.sources.map((s, i) => <option value={"s:" + i} key={i}>
          {matches.includes(i) ? "Possible match · " : ""}{s.fact ? "Library" : "Research"} · {s.label}</option>)}
      </select>
    </label>
    {choice.startsWith("c:") && <div className={grid}>
      <label>Exact passage<textarea required maxLength={600} className={field} name="quote" /></label>
      <label>Start offset for repeated text (optional)<input className={field} name="start" type="number" min="0" /></label>
    </div>}
    {choice.startsWith("s:") && source && <p>{source.source} · {source.status ?? "Research"} · {source.confidence}% · {source.excerpt}</p>}
  </>;
}

function references(data: Story, form: FormData) {
  const choice = String(form.get("evidence") || "");
  if (!choice) return [];
  const key = choice.slice(2);
  if (choice.startsWith("s:")) {
    const source = data.sources[Number(key)];
    return [source.fact ? { fact: source.fact } : { research: source.research }];
  }
  return [{ chapter: key, revision: data.chapters.find(c => c.id === key)?.revision, quote: form.get("quote"),
    start: form.get("start") ? Number(form.get("start")) : null }];
}

function NewRecord({ data, send }: Props) {
  const [category, choose] = useState("observation");
  return <details className={panel}>
    <summary className={summary}>Record an observation, question, idea or ruling</summary>
    <form className="space-y-3" onSubmit={e => {
      e.preventDefault();
      const f = new FormData(e.currentTarget);
      send({ action: "create", refs: references(data, f), reason: f.get("explanation"), candidate: {
        category, content: f.get("content"), branch: f.get("branch"), perspective: f.get("perspective"),
        time: Number(f.get("time")), confidence: Number(f.get("confidence")), explanation: f.get("explanation"),
        conclusion: f.get("conclusion") || "unknown",
      } });
    }}>
      <div className={grid}>
        <label>Record type<select className={field} value={category} onChange={e => choose(e.target.value)}>
          {["observation", "question", "idea", "ruling"].map(n => <option key={n}>{n}</option>)}
        </select></label>
        {category === "observation" && <label>Conclusion<select className={field} name="conclusion">
          {["verified", "inferred", "estimated", "disputed", "unknown"].map(n => <option key={n}>{n}</option>)}
        </select></label>}
        <label>Branch<input className={field} name="branch" required defaultValue="main" /></label>
        <label>Perspective<input className={field} name="perspective" required defaultValue="narrator" /></label>
        <label>Known from story time<input className={field} type="number" name="time" min="0" defaultValue="0" required /></label>
        <label>Confidence % (0 if unassessed)<input className={field} name="confidence" type="number" min="0" max="100" defaultValue="0" /></label>
      </div>
      <label className="block">Statement or question<textarea className={field} name="content" maxLength={600} required /></label>
      <label className="block">Reasoning and assumptions<input className={field} name="explanation" maxLength={600} required /></label>
      {category !== "idea" && <EvidencePicker data={data} />}
      <Button type="submit" size="sm">Add for review</Button>
    </form>
  </details>;
}

function RecordReview({ data, item, send }: Props & { item: Assertion }) {
  const [reason, set] = useState("");
  const closed = item.decision === "rejected";
  const codex = item.origin === "codex" && item.decision === "pending";
  const change = (action: string, fields = {}) => send({ action, id: item.id, reason, ...fields });
  return <details className={panel}>
    <summary className={summary}>{item.state} · {item.content}</summary>
    <p>{item.category} / {item.conclusion} · {item.origin} · {item.confidence ? item.confidence + "% confidence" : "Confidence unassessed"}</p>
    <p>{item.branch} / {item.perspective} · from {item.time} · {item.checks.filter(Boolean).length} of {item.refs.length} references current</p>
    <p>{item.explanation}</p>
    {item.origin === "private-reference" && <p className="break-all text-xs">Private receipt and note · {item.source}</p>}
    {item.depends.length > 0 && <p>Required memories · {item.depends.join(", ")}</p>}
    {item.fallback && <p>{item.fallback}</p>}
    {item.matches.map(i => <p key={i}>Possible match · {data.sources[i].label}</p>)}
    {codex && <p>Accept or dismiss this suggestion in the Codex.</p>}
    {!closed && !codex && <label className="block">Review reason
      <input className={field} value={reason} onChange={e => set(e.target.value)} maxLength={600} />
    </label>}
    {item.refs.map((r, i) => {
      const opt = data.sources.find(s => r.research ? s.research === r.research : r.claim && s.claim === r.claim);
      return <div key={i} className={row}>
        <p>{r.context && "Question only · "}{item.checks[i] ? "Current" : "Lost support"} · {r.chapter
          ? "Ch " + r.number + " / scene " + r.scene + " / r" + r.revision + " / " + r.start + "–" + r.end
          : opt ? opt.source + " · " + opt.label : "Unavailable source"}</p>
        {r.quote && <q>{r.quote}</q>}
        {!closed && !codex && <Button size="sm" variant="ghost" disabled={!reason.trim()}
          onClick={() => change("remove", { index: i })}>Remove reference</Button>}
      </div>;
    })}
    {!closed && !codex && <>
      {item.category !== "idea" && <form className="space-y-2" onSubmit={e => {
        e.preventDefault(); change("attach", { refs: references(data, new FormData(e.currentTarget)) });
      }}>
        <EvidencePicker data={data} matches={item.matches} />
        <Button type="submit" size="sm" variant="secondary" disabled={!reason.trim()}>Attach reference</Button>
      </form>}
      <form className={row} onSubmit={e => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        change("approve", { answer: form.get("answer") || "", conclusion: form.get("conclusion"),
          confidence: Number(form.get("confidence")) });
      }}>
        {item.category !== "idea" && (item.category === "ruling" || item.supported) && <>
          {item.category !== "ruling" && <label>{item.category === "question" ? "Supported answer" : "Corrected statement (optional)"}
            <input className={field} name="answer" maxLength={600} required={item.category === "question"} /></label>}
          {item.category !== "ruling" && <label>Decision<select className={field} name="conclusion" defaultValue={item.conclusion}>
            {["verified", "inferred", "estimated"].map(n => <option key={n}>{n}</option>)}
          </select></label>}
          <label>Confidence %<input className={field} type="number" name="confidence" min="0" max="100" defaultValue={item.confidence} /></label>
          <Button size="sm" type="submit" disabled={!reason.trim()}>Approve record</Button>
        </>}
        <Button size="sm" variant="secondary" disabled={!reason.trim()} onClick={() => change("reject")}>Reject record</Button>
      </form>
    </>}
    <details><summary className={summary}>Record history</summary>
      {item.history.map((h, i) => <p key={i}>{h.at} · {h.action} · {h.content} · {h.conclusion} · {h.reason}</p>)}
    </details>
  </details>;
}

export function StoryReview({ pid }: { pid: string }) {
  const [open, toggle] = useState(false);
  const [all, expand] = useState(false);
  const client = useQueryClient();
  const key = ["p", pid, "story"];
  const query = useQuery({ queryKey: key, queryFn: () => story.get(pid), enabled: open, gcTime: 0,
    refetchOnWindowFocus: true });
  const data = query.data;
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => story.save(pid, { ...body, confirmation: data?.confirmation }),
    onSuccess: result => {
      client.setQueryData(key, result);
      void client.invalidateQueries({ queryKey: ["p", pid, "memory"] });
    },
  });
  const list = data?.items.filter(i => all || data.queue.includes(i.id));
  return <details className={panel + " mt-6"} onToggle={e => {
    if (e.target !== e.currentTarget) return;
    toggle(e.currentTarget.open);
    if (!e.currentTarget.open) client.removeQueries({ queryKey: key });
  }}>
    <summary className={summary}>Story evidence and open questions</summary>
    {open && <>
      <div className={row}>
        <p>Only approved main-branch narrator records can enter recall. Existing access rules still apply.</p>
        <Button size="sm" variant="secondary" onClick={() => { save.reset(); void query.refetch(); void client.invalidateQueries({ queryKey: ["p", pid, "memory"] }); }}>Refresh evidence</Button>
      </div>
      {(save.error || query.error) && <p role="alert">{(save.error ?? query.error)?.message}</p>}
      {data && !query.error && <fieldset disabled={save.isPending || query.isFetching} className="min-w-0 space-y-3" key={data.confirmation}>
        <Preferences data={data} send={save.mutate} />
        <NewRecord data={data} send={save.mutate} />
        <div className={row}>
          <strong>Needs review · {data.queue.length}</strong>
          <label><input type="checkbox" checked={all} onChange={e => expand(e.target.checked)} /> Show all records</label>
        </div>
        {list?.map(item => <RecordReview key={item.id} data={data} item={item} send={save.mutate} />)}
      </fieldset>}
    </>}
  </details>;
}
