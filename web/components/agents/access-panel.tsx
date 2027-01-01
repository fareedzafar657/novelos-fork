"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { Field, Input } from "@/components/ui/field";
import { accessApi, type Grant, type Kind, type Policy, type ReviewItem, type Scene } from "@/lib/api/access";
import { agentsApi, type Agent } from "@/lib/api/agents";
import { bk, bookApi } from "@/lib/api/book";
import { usePreviewCheck } from "@/lib/use-preview-check";
import { friendlyError } from "@/lib/errors";

const selector = "w-full min-w-0 rounded-lg border border-rule bg-sheet p-2 text-sm";
const notice = "text-sm text-muted";
const kinds = { memory: "Memory", chapter: "Chapter", codex: "Codex entry", message: "Room message" };

export function useAccess(id: string) {
  return useQuery({ queryKey: ["p", id, "access"], queryFn: () => accessApi.settings(id), gcTime: 0 });
}

function useChange(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (save: () => Promise<unknown>) => save(),
    onSettled: () => qc.invalidateQueries({ queryKey: ["p", id] }),
  });
}

function Positions({ time, position, update, scene = false }: {
  time: number; position: number; update: (t: number, p: number) => void; scene?: boolean;
}) {
  return <div className="grid grid-cols-2 gap-3">
    <Field label={scene ? "Story time" : "Known from"}>
      <Input type="number" min={0} required value={time} onChange={e => update(Number(e.target.value), position)} />
    </Field>
    <Field label={scene ? "Reading position" : "Reveal at"}>
      <Input type="number" min={0} required value={position} onChange={e => update(time, Number(e.target.value))} />
    </Field>
  </div>;
}

function Review({ id, kind, item, agents, policy }: {
  id: string; kind: Kind; item: ReviewItem; agents: Agent[]; policy: Policy;
}) {
  const change = useChange(id);
  const content = useQuery({ queryKey: ["p", id, "access", "review", kind, item.id, item.stamp],
    queryFn: () => accessApi.content(id, kind, item.id), gcTime: 0 });
  const [grant, set] = useState<Grant>(() => item.grant ?? {
    audiences: [], operations: ["context"], known_from: 0, reveal_at: 0,
  });
  const toggle = (key: "audiences" | "operations", value: string) => {
    const selected = grant[key];
    set({ ...grant, [key]: selected.includes(value) ? selected.filter(x => x !== value) : [...selected, value] });
  };
  const option = (key: "audiences" | "operations", value: string, label: string) =>
    <label key={value} className="flex items-center gap-2">
      <input type="checkbox" checked={grant[key].includes(value)} onChange={() => toggle(key, value)} />{label}
    </label>;
  const viewpoints = [...new Set([...Object.values(policy.scenes).map(s => s.viewpoint),
    ...grant.audiences.filter(a => a.startsWith("character:")).map(a => a.slice(10))].filter(Boolean))];
  const save = (value: Grant | null) => change.mutate(() => accessApi.review(id, policy.revision, kind, item, value));
  return <div className="space-y-3 text-sm">
    <p className={notice}>{item.grant ? "Approved for the selected audiences and uses." :
      item.changed ? "Changed since approval. Sharing paused." : "Private to the studio until approved."}</p>
    {content.isError && <p role="alert">{friendlyError(content.error)}</p>}
    {content.data && <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-wash p-3 font-prose">{content.data.text}</pre>}
    <fieldset className="flex flex-wrap gap-3"><legend className="mb-2 font-semibold">Allowed uses</legend>
      {option("operations", "context", "Local context")}
      {kind === "chapter" && option("operations", "beta", "Beta links")}
      {kind === "memory" && option("operations", "mcp", "MCP recall")}
    </fieldset>
    <fieldset className="flex flex-wrap gap-3"><legend className="mb-2 font-semibold">Audiences</legend>
      {option("audiences", "author", "Author planning")}
      {option("audiences", "reader", "Reader")}
      {option("audiences", "narrator", "Narrator")}
      {kind === "memory" && option("audiences", "mcp", "Connected MCP clients")}
      {viewpoints.map(v => option("audiences", "character:" + v, "POV · " + v))}
      {agents.map(a => option("audiences", "agent:" + a.id, a.name))}
    </fieldset>
    <Positions time={grant.known_from} position={grant.reveal_at}
      update={(known_from, reveal_at) => set({ ...grant, known_from, reveal_at })} />
    {grant.operations.includes("mcp") && <p>MCP recall shares this memory with connected tools only when both positions and its starting chapter are zero.</p>}
    {grant.operations.includes("beta") && <p>Reader approval shares this exact chapter with all active beta links whose round includes it.</p>}
    <div className="flex gap-2">
      <Button size="sm" onClick={() => save(grant)} disabled={change.isPending || content.data?.stamp !== item.stamp ||
        !grant.audiences.length || !grant.operations.length}>Approve access</Button>
      {(item.grant || item.changed) && <Button size="sm" variant="ghost" disabled={change.isPending} onClick={() => save(null)}>Revoke access</Button>}
    </div>
    {change.isError && <p role="alert">{friendlyError(change.error)}</p>}
  </div>;
}

function SceneEditor({ id, cid, scene, revision }: { id: string; cid: string; scene?: Scene; revision: number }) {
  const change = useChange(id);
  const [value, set] = useState(scene ?? { time: 0, position: 0, viewpoint: "" });
  return <div className="space-y-3">
    <Positions time={value.time} position={value.position} scene update={(time, position) => set({ ...value, time, position })} />
    <Field label="Viewpoint character"><Input value={value.viewpoint} placeholder="Leave blank for narrator only"
      onChange={e => set({ ...value, viewpoint: e.target.value })} /></Field>
    <Button size="sm" disabled={change.isPending}
      onClick={() => change.mutate(() => accessApi.scene(id, revision, cid, { ...value, viewpoint: value.viewpoint.trim() }))}>
      Save scene boundary</Button>
    {change.isError && <p role="alert">{friendlyError(change.error)}</p>}
  </div>;
}

function Preview({ id, revision, agent, chapter }: { id: string; revision: number; agent: string; chapter: number }) {
  const [warning, warn] = useState("");
  const [task, setTask] = useState("draft");
  const qc = useQueryClient();
  const preview = useMutation({ gcTime: 0,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["p", id, "access"], exact: true }),
    mutationFn: async () => {
      const thread = task === "chat" ? await agentsApi.chapterThread(id, chapter) : undefined;
      const pack = await accessApi.preview(id, revision, agent, chapter, task, thread?.id);
      return { ...pack, thread: thread?.id };
    } });
  usePreviewCheck(id, preview.data, async () => {
    const status = await accessApi.status(id, revision, agent, chapter, task, preview.data?.thread);
    return status.snapshot === preview.data?.snapshot;
  }, () => {
    preview.reset();
    warn("Context changed or access could not be verified. Preview context again.");
  });
  return <div className="space-y-3">
    <select className={selector} aria-label="Preview audience" value={task} disabled={preview.isPending}
      onChange={e => { preview.reset(); warn(""); setTask(e.target.value); }}>
      <option value="draft">Scene prose</option><option value="plan">Author planning</option><option value="chat">Chapter chat</option>
      <option value="edit">Editing</option><option value="revise">Revision</option>
      <option value="check">Continuity check</option><option value="voice">Voice review</option>
    </select>
    <Button size="sm" disabled={preview.isPending || !agent} onClick={() => { warn(""); preview.mutate(); }}>Preview context</Button>
    {warning && <p role="alert">{warning}</p>}
    {preview.isError && <p role="alert">{friendlyError(preview.error)}</p>}
    {preview.data && preview.data.revision === revision && <div aria-label="Approved context" className="space-y-2">
      <pre className="max-h-52 overflow-auto whitespace-pre-wrap break-words">{preview.data.user}</pre>
      <details><summary className="cursor-pointer">System prompt and binding rulings</summary>
        <pre className="max-h-52 overflow-auto whitespace-pre-wrap break-words">{preview.data.system}</pre>
      </details>
    </div>}
  </div>;
}

function Controls({ id, policy, agents }: { id: string; policy: Policy; agents: Agent[] }) {
  const [kind, setKind] = useState<Kind>("memory");
  const [offset, page] = useState(0);
  const [record, pick] = useState("");
  const [previewEpoch, resetPreview] = useState(0);
  useEffect(() => {
    const clear = (event: Event) => {
      if ((event as CustomEvent<string>).detail === id) resetPreview(n => n + 1);
    };
    window.addEventListener("novelos:scope-changed", clear);
    return () => window.removeEventListener("novelos:scope-changed", clear);
  }, [id]);
  const [chapter, setChapter] = useState("");
  const [agent, setAgent] = useState("");
  const chapters = useQuery({ queryKey: bk.chapters(id), queryFn: () => bookApi.chapters(id) });
  const ch = chapters.data?.find(c => c.id === chapter) ?? chapters.data?.[0];
  const rows = useQuery({ queryKey: ["p", id, "access", "records", policy.revision, kind, offset],
    queryFn: () => accessApi.records(id, kind, offset), gcTime: 0 });
  const item = rows.data?.items.find(i => i.id === record) ?? rows.data?.items[0];
  const aid = agents.find(a => a.id === agent)?.id ?? agents[0]?.id ?? "";
  return <div className="mt-4 space-y-4">
    <p className={notice}>The studio owns this book. A scene needs the selected agent, narrator, reader and any named viewpoint. Planning needs the agent and author. Both timing limits apply. Previews stay local.</p>
    <div className="grid gap-6 lg:grid-cols-2">
      <div className="min-w-0 space-y-3">
        <h3 className="font-semibold">Scene boundary</h3>
        {!ch ? <p>Create a chapter to set its scene boundary.</p> : <>
          <select className={selector} aria-label="Scene chapter" value={ch.id} onChange={e => setChapter(e.target.value)}>
            {chapters.data?.map(c => <option key={c.id} value={c.id}>{c.number} · {c.title}</option>)}
          </select>
          <SceneEditor key={ch.id + policy.revision} id={id} cid={ch.id} scene={policy.scenes[ch.id]} revision={policy.revision} />
          <select className={selector} aria-label="Preview agent" value={aid} onChange={e => setAgent(e.target.value)}>
            {agents.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
          {policy.scenes[ch.id] && <Preview key={[id, ch.id, ch.revision, aid, policy.revision, previewEpoch].join("-")}
            id={id} revision={policy.revision} agent={aid} chapter={ch.number} />}
        </>}
      </div>
      <div className="min-w-0 space-y-3">
        <h3 className="font-semibold">Review a record</h3>
        <select className={selector} aria-label="Record type" value={kind}
          onChange={e => { setKind(e.target.value as Kind); page(0); pick(""); }}>
          {Object.entries(kinds).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
        {rows.isError && <p role="alert">{friendlyError(rows.error)}</p>}
        {rows.isPending && <p>Loading records…</p>}
        {rows.data && !item && <p>No records here yet.</p>}
        {item && <>
          <select className={selector} aria-label="Record to review" value={item.id} onChange={e => pick(e.target.value)}>
            {rows.data?.items.map(i => <option key={i.id} value={i.id}>{i.grant ? "Approved" : "Private"} · {i.label}</option>)}
          </select>
          <Review key={item.id + item.stamp + policy.revision} id={id} kind={kind} item={item} agents={agents} policy={policy} />
        </>}
        {offset > 0 && <button onClick={() => page(offset - 100)}>Previous records</button>}
        {rows.data?.more && <button onClick={() => page(offset + 100)}>More records</button>}
      </div>
    </div>
    <details><summary className="cursor-pointer font-medium">Recent access history</summary>
      <ul className="max-h-56 overflow-auto">{policy.history.map(entry =>
        <li key={entry.id} className="border-b border-rule py-2 text-xs break-words">
          {entry.created_at.slice(0, 19).replace("T", " ")} UTC · {entry.operation} · {entry.recipient}
          <p className="text-muted">{entry.resources.join(", ")}</p>
        </li>)}</ul>
    </details>
  </div>;
}

export function AccessPanel({ id, agents }: { id: string; agents: Agent[] }) {
  const settings = useAccess(id);
  const change = useChange(id);
  const { confirm, dialog } = useConfirm();
  return <section className="mt-6 rounded-xl border border-rule p-4 text-sm">
    <h2 className="font-semibold">Ownership and disclosure</h2>
    {settings.isPending && <p>Checking permissions…</p>}
    {settings.isError && <p role="alert">{friendlyError(settings.error)}</p>}
    {settings.data?.protected === false && <div className="mt-2 space-y-3">
      <p className={notice}>This book uses the original sharing rules. Protected mode is for local review and editing. It pauses AI runs, exports and portable backups.</p>
      <Button size="sm" variant="ghost" disabled={change.isPending} onClick={async () => {
        if (await confirm({ title: "Protect this book?", confirmLabel: "Protect book",
          body: "This is a one-way conversion. Back up first. All records become private until reviewed. Existing beta links lose access until chapters are approved. AI runs, exports and portable backups will pause." }))
          change.mutate(() => accessApi.protect(id));
      }}>Review protection options</Button>
      {change.isError && <p role="alert">{friendlyError(change.error)}</p>}
    </div>}
    {settings.data?.protected && <Controls id={id} policy={settings.data} agents={agents.filter(a => a.enabled)} />}
    {dialog}
  </section>;
}
