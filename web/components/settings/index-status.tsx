"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { projectsApi, qk } from "@/lib/api";
import { retrieval, type Profile } from "@/lib/api/retrieval";
import { CanonSupport, SupportLabel } from "@/components/research/canon-support";

const field = "mt-1 block w-full rounded-md border border-rule bg-paper p-2 text-ink";
const row = "flex flex-wrap items-end gap-3";

export function IndexStatus() {
  const [open, toggle] = useState(false);
  const [pid, choose] = useState("");
  const projects = useQuery({ queryKey: qk.projects, queryFn: projectsApi.list, enabled: open });
  return <details className="mt-5 space-y-4 rounded-xl border border-rule bg-sheet p-5 text-sm text-body"
    onToggle={e => { if (e.target === e.currentTarget) toggle(e.currentTarget.open); }}>
    <summary className="cursor-pointer font-semibold text-ink">Search and embedding indexes</summary>
    {open && <>
      <label className="block">Search book<select className={field} value={pid} onChange={e => choose(e.target.value)}>
        <option value="">Select a book</option>
        {projects.data?.map(p => <option key={p.id} value={p.id}>{p.title}</option>)}
      </select></label>
      {projects.error && <p role="alert">{projects.error.message}</p>}
      {pid && <Workspace key={pid} pid={pid} />}
    </>}
  </details>;
}

function Workspace({ pid }: { pid: string }) {
  const [profile, set] = useState<Profile>({ kind: "memory", provider: "ollama", model: "", dimension: 768,
    version: "1", languages: "en,ja" });
  const list = useQuery({ queryKey: ["indexes", pid], queryFn: () => retrieval.list(pid), retry: false,
    refetchInterval: q => q.state.data?.some(g => g.status === "building") ? 2000 : false });
  const control = useMutation({
    mutationFn: ({ id, action }: { id: string; action: string }) => retrieval.change(pid, id, action),
    onSuccess: () => { void list.refetch(); },
  });
  const build = useMutation({ mutationFn: () => retrieval.build(pid, profile),
    onSuccess: () => { void list.refetch(); } });
  const request = useRef(0);
  const [preview, show] = useState<Awaited<ReturnType<typeof retrieval.search>>>();
  useEffect(() => () => { request.current++; }, []);
  const search = useMutation({ mutationFn: async (form: FormData) => {
    const token = ++request.current;
    const scope = { query: form.get("query"), kind: form.get("kind"),
      chapter: form.get("chapter") ? Number(form.get("chapter")) : null };
    if (form.get("mode") !== "quick") return retrieval.search(pid, { ...scope, mode: form.get("mode") });
    const first = await retrieval.search(pid, { ...scope, mode: "lexical" });
    if (request.current !== token || first.ambiguity.length) return first;
    show(first);
    try {
      return await retrieval.search(pid, { ...scope, mode: "hybrid", quick: true });
    } finally {
      if (request.current === token) show(undefined);
    }
  }, gcTime: 0 });
  const result = search.isPending ? preview : search.data;
  return <>
    <form className={row} onSubmit={e => { e.preventDefault(); search.mutate(new FormData(e.currentTarget)); }}>
      <label className="min-w-0 flex-1">Search question<input name="query" className={field} required maxLength={600} /></label>
      <label>Method<select name="mode" className={field}>
        <option value="lexical">Keywords</option><option value="hybrid">Hybrid</option><option value="vector">Vector only</option>
        <option value="quick">Quick hybrid</option>
      </select></label>
      <label>Search within<select name="kind" className={field}>
        <option value="all">All eligible</option><option value="memory">Memory</option><option value="library">Library</option>
      </select></label>
      <label>Chapter cut<input type="number" name="chapter" min="1" className={field + " max-w-24"} /></label>
      <Button type="submit" disabled={search.isPending}>Run search</Button>
    </form>
    <p>Quick hybrid shows keyword matches first. It requests a 1.35 second limit on large PostgreSQL memory vector scans.</p>
    <p>Chapter cuts use time-scoped memories. Library search is for untimed author queries.
      Hybrid and vector queries may send the question to each approved embedding provider.</p>
    {search.error && <p role="alert">{search.error.message}</p>}
    {result && <div className="space-y-2" aria-live="polite">
      {search.isPending ? <p role="status">Keyword preview · checking vector matches…</p>
        : <CanonSupport result={result.sufficiency} />}
      {result.coverage.memory === "scan interrupted"
        ? <p role="status">Memory vector scan interrupted. Showing keyword matches for memory. Choose Hybrid to wait for the full scan.</p>
        : result.fallback && <p>Semantic search unavailable. Showing keyword matches.</p>}
      {Object.entries(result.coverage).map(([kind, state]) => <p key={kind}>{kind} · {state}</p>)}
      {result.ambiguity.length > 0 ? <p>Which did you mean? {result.ambiguity.join(" / ")}</p>
        : !result.hits.length && !search.isPending && <p>No eligible results.</p>}
      {result.hits.map(h => <article className="break-words rounded-lg border border-rule p-3" key={h.id}>
        {!search.isPending && h.kind === "library" && <SupportLabel result={result.sufficiency} id={h.id} />}
        <p className="font-semibold text-ink">{h.text}</p>
        <p>{h.kind} · {h.status} · {h.locator}</p>
        <small>{Object.entries(h.ranks).map(([method, rank]) => method + " #" + rank).join(" · ")}</small>
      </article>)}
    </div>}
    {list.error ? <p>{list.error.message}</p> : <>
      <p className="font-semibold text-ink">Embedding profiles</p>
      <p>Set an embedding grant under processing permissions. Builds need background approval for manuscript or library sources.
        Questions need interactive approval for both categories. Changing the model, dimensions, languages or revision starts a separate index.</p>
      <form className="grid gap-3 sm:grid-cols-3" onSubmit={e => { e.preventDefault(); build.mutate(); }}>
        <label>Content<select className={field} value={profile.kind}
          onChange={e => set({ ...profile, kind: e.target.value as Profile["kind"] })}>
          <option value="memory">Memory</option><option value="library">Library</option>
        </select></label>
        <label>Encoder<select className={field} value={profile.provider}
          onChange={e => set({ ...profile, provider: e.target.value as Profile["provider"], model: "" })}>
          <option value="ollama">Local Ollama</option><option value="openai">OpenAI API</option>
        </select></label>
        <label>Embedding model<input className={field} value={profile.model} required
          onChange={e => set({ ...profile, model: e.target.value })} /></label>
        <label>Dimensions<input type="number" min="1" max="8192" className={field} required value={profile.dimension}
          onChange={e => set({ ...profile, dimension: Number(e.target.value) })} /></label>
        <label>Languages<input className={field} value={profile.languages} required
          onChange={e => set({ ...profile, languages: e.target.value })} /></label>
        <label>Model revision<input className={field} value={profile.version} required
          onChange={e => set({ ...profile, version: e.target.value })} /></label>
        <Button type="submit" disabled={build.isPending}>Build or refresh</Button>
      </form>
      {(control.error || build.error) && <p role="alert">{(control.error ?? build.error)?.message}</p>}
      {list.data?.map(g => <article key={g.id} className="space-y-2 rounded-lg border border-rule p-3">
        <p className="break-words">{g.profile.kind} · {g.profile.provider} / {g.profile.model} · {g.profile.dimension}d
          {" · "}{g.profile.languages} · v{g.profile.version} · <strong>{g.status}</strong></p>
        <progress className="w-full" max={Math.max(1, g.total)} value={g.done} />
        <p>{g.done} / {g.total} · {g.reused} reused {g.eta !== null && " · about " + g.eta + "s remaining"} {g.reason}</p>
        <div className={row}>
          <Button size="sm" variant="ghost" onClick={() => set(g.profile)}>Use profile</Button>
          {(g.status === "building" ? ["pause", "cancel"] : g.status === "previous" ? ["rollback"] :
            g.status === "active" ? [] : g.status === "cancelled" ? ["resume"] : ["resume", "cancel"]).map(action =>
            <Button key={action} size="sm" variant="secondary" disabled={control.isPending}
              onClick={() => { search.reset(); control.mutate({ id: g.id, action }); }}>{action}</Button>)}
        </div>
      </article>)}
    </>}
  </>;
}
