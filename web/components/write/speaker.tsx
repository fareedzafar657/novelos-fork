"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { friendlyError } from "@/lib/errors";

export type Entry = {
  id: string; event: string; observer: string; text: string; evidence: string; kind: string;
  confidence: string; scene_only: boolean; approved: boolean; audience?: string; dimension?: string; score?: number;
  layer?: string; source?: string; replaces?: string; setting?: string; until?: string; trust: string;
};
export type View = {
  timeline_revision: number; revision: number; variants: string[];
  events: {id: string; label: string; earliest?: string; chapter?: string; number?: number;
    revision?: number; actor?: string; kind: string; about?: string}[];
  active: string[]; previous: string[]; stale: string[]; valid: string[]; entries: Entry[];
};
export type Lens = {
  event: string; speaker: string; listener: string; setting: string;
  variant: string; revision: number; timeline_revision: number;
};

export function historyUrl(id: string) { return `/projects/${id}/perspectives`; }

export function useHistory(id: string, variant: string, event = "", before = "") {
  const query = new URLSearchParams({variant});
  if (event) query.set("event", event);
  if (before) query.set("before", before);
  return useQuery({
    queryKey: ["perspectives", id, variant, event, before],
    queryFn: () => api.get<View>(historyUrl(id) + "?" + query),
    gcTime: 0, retry: false, refetchOnWindowFocus: false,
  });
}

export const emptyLens: Lens = { event: "", speaker: "", listener: "", setting: "private",
  variant: "main", revision: 0, timeline_revision: 0 };

export function Speaker({id, chapterId, revision, lens, change}: {
  id: string; chapterId: string; revision: number; lens: Lens; change: (value: Lens) => void;
}) {
  const {data, error} = useHistory(id, lens.variant, lens.event);
  if (error) return <p role="alert">{friendlyError(error)}</p>;
  if (!data) return <p>Loading perspectives...</p>;
  const scenes = data.events.filter(e => e.chapter === chapterId && e.revision === revision && data.valid.includes(e.id));
  const names = [...new Set([...data.entries.map(a => a.observer), ...data.events.map(e => e.actor)].filter(Boolean))];
  const update = (patch: Partial<Lens>) => change({...lens, ...patch,
    revision: data.revision, timeline_revision: data.timeline_revision});
  const style = "rounded border border-rule bg-paper p-1 max-w-full";
  return <div className="space-y-2">
    <p>Only approved speaker cues and any selection for review go to the model. Check names and access before sending.</p>
    <div className="flex flex-wrap gap-2">
      <select className={style} aria-label="Dialogue timeline" value={lens.variant}
        onChange={e => change({...emptyLens, variant:e.target.value})}>
        {data.variants.map(v => <option key={v}>{v}</option>)}</select>
      <select className={style} aria-label="Dialogue event" value={lens.event} onChange={e => update({event:e.target.value})}>
        <option value="">Choose anchored event</option>
        {scenes.map(e => <option key={e.id} value={e.id}>{e.earliest} / {e.label}</option>)}</select>
      <datalist id="participants">{names.map(n => <option key={n} value={n}/>)}</datalist>
      {(["speaker","listener"] as const).map(k => <input key={k} aria-label={k} placeholder={k}
        className={style} list="participants" value={lens[k]} onChange={e => update({[k]:e.target.value})}/>)}
      <select className={style} aria-label="Conversation setting" value={lens.setting} onChange={e => update({setting:e.target.value})}>
        <option>private</option><option>public</option></select>
    </div>
    {!scenes.length && <p>Anchor a dated timeline event to this saved chapter revision first.</p>}
  </div>;
}
