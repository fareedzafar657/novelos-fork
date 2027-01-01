"use client";

import Image from "next/image";
import { useRef, useState, type PointerEvent } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Field, Input, Textarea, inputClass } from "@/components/ui/field";
import { api } from "@/lib/api";
import type { Receipt } from "@/lib/api/sources";

const labels = {
  text: "Transcription", translation: "Translation alternative", speakers: "Speakers by line",
  observations: "Visible details and actions", inference: "Possible emotions and motives",
  continuity: "Movement, combat and continuity",
};
const fields = Object.keys(labels) as (keyof typeof labels)[];
const blank = { text: "", translation: "", speakers: "", observations: "", inference: "", continuity: "", confidence: 50 };
type Item = {
  id: number; page: number; box: number[]; script: string; rtl: boolean; previous: number;
  engine: string; model: string; order: number; reading: typeof blank; status: string;
  unresolved?: boolean; threshold: number; uncertain: boolean; conflict: boolean; current: boolean; stale: boolean; created: string;
  lines: { text: string; confidence: number; box: number[] }[];
};
type State = { revision: number; items: Item[] };
type Page = State & {
  image: string; panels: number[][]; local: string[];
  routes: { engine: string; model: string; cost: number }[];
};
const full = [0, 0, 1000, 1000];

export function PanelReview({ root, row, page, navigate }: {
  root: string; row: Receipt; page: number; navigate: (page: number) => void;
}) {
  const url = root + "/" + row.id + "/visual";
  const japanese = /^(ja|jp|jpn|japanese)$/i.test(row.language);
  const [open, toggle] = useState(false);
  const [script, language] = useState(japanese ? "jpn_vert" : "eng");
  const [rtl, direction] = useState(japanese || row.family === "manga");
  const [box, crop] = useState(full);
  const [order, position] = useState(1);
  const [previous, link] = useState(0);
  const [threshold, limit] = useState(80);
  const [reading, edit] = useState(blank);
  const [unresolved, hold] = useState(false);
  const [search, find] = useState("");
  const [onlyRegion, restrict] = useState(false);
  const [selection, choose] = useState<number[]>([]);
  const [saved, save] = useState<State>();
  const origin = useRef<number[]>([]);
  const query = useQuery({
    queryKey: ["visual", root, row.id, page, script, rtl],
    queryFn: () => api.get<Page>(url + "/" + page + "?script=" + script + "&rtl=" + rtl),
    enabled: open, gcTime: 0, retry: false, refetchOnWindowFocus: false,
  });
  const data = query.data;
  const state = saved && saved.revision >= (data?.revision ?? 0) ? saved : data;
  const items = state?.items ?? [];
  const term = search.normalize("NFKC").trim().toLowerCase();
  const matches = items.filter(i =>
    (!onlyRegion || (i.page === page && i.box.join() === box.join())) &&
    (!term || fields.some(k => i.reading[k].normalize("NFKC").toLowerCase().includes(term))));
  const previousItems = items.filter(i => i.current && !i.stale &&
    (i.page < page || (i.page === page && i.order < order)) && !(i.page === page && i.box.join() === box.join()));
  const write = useMutation({
    mutationFn: ({ engine, model = "" }: { engine: string; model?: string }) => engine === "review"
      ? api.post<State>(url + "/review", { revision: state?.revision, ids: selection })
      : api.post<State>(url, { revision: state?.revision, page, box, order, script, rtl, threshold, engine, model,
        confirmed: !!model, previous, ...(engine === "manual" ? { reading, unresolved } : {}) }),
    onSuccess: result => { save(result); choose([]); edit(blank); hold(false); find(""); },
  });
  function region(next: number[], rank: number, item?: Item) {
    hold(!!item?.unresolved);
    crop(next); position(rank); link(item?.previous && items.some(i => i.id === item.previous && i.current && !i.stale) ? item.previous : 0); edit(item?.reading ?? blank);
    if (item) { language(item.script); direction(item.rtl); limit(item.threshold); }
  }
  function point(e: PointerEvent<HTMLDivElement>) {
    const rect = e.currentTarget.getBoundingClientRect();
    return [(e.clientX - rect.left) / rect.width, (e.clientY - rect.top) / rect.height]
      .map(v => Math.round(Math.max(0, Math.min(1, v)) * 1000));
  }
  function drag(e: PointerEvent<HTMLDivElement>) {
    const [a, b] = origin.current;
    if (a === undefined) return;
    const [x, y] = point(e);
    if (Math.abs(a - x) > 4 && Math.abs(b - y) > 4)
      region([Math.min(a, x), Math.min(b, y), Math.max(a, x), Math.max(b, y)], order);
  }
  if (!open) return <Button variant="secondary" onClick={() => toggle(true)}>Review panels</Button>;
  return <fieldset disabled={write.isPending} className="min-w-0 space-y-4 border-t border-rule pt-4">
    <div className="flex flex-wrap items-center gap-3">
      <strong>Page {page} / visual review</strong>
      <select className="border border-rule bg-paper p-2" aria-label="Text direction" value={script}
        onChange={e => language(e.target.value)}>
        <option value="eng">English</option><option value="jpn">Japanese horizontal</option>
        <option value="jpn_vert">Japanese vertical</option>
      </select>
      <label><input type="checkbox" checked={rtl} onChange={e => direction(e.target.checked)} /> Right to left</label>
      <Button variant="ghost" onClick={() => toggle(false)}>Hide panels</Button>
    </div>
    {query.isFetching && <p role="status">Rendering page…</p>}
    {query.error && <p role="alert">{query.error.message}</p>}
    {data && <>
      <div className="grid items-start gap-5 md:grid-cols-2">
        <div className="min-w-0 space-y-3">
          <p>Select a suggested panel or drag around a speech bubble. Verify the order before saving.</p>
          <div className="relative cursor-crosshair touch-none select-none"
            onPointerDown={e => { origin.current = point(e); e.currentTarget.setPointerCapture(e.pointerId); }}
            onPointerMove={drag} onPointerCancel={() => { origin.current = []; }}
            onPointerUp={e => { drag(e); origin.current = []; }}>
            <Image unoptimized draggable={false} src={"data:image/jpeg;base64," + data.image}
              className="block h-auto w-full" width={800} height={1000} alt={"Source page " + page} />
            <div className="pointer-events-none absolute border-2 border-blue-500 bg-blue-500/10"
              style={{ left: box[0]/10+"%", top: box[1]/10+"%", width: (box[2]-box[0])/10+"%", height: (box[3]-box[1])/10+"%" }} />
          </div>
          <div className="flex flex-wrap gap-1">
            {data.panels.map((p, i) => <Button key={i} size="sm" variant="secondary" onClick={() => region(p, i+1)}>
              Panel {i+1}</Button>)}
            <Button size="sm" variant="ghost" onClick={() => region(full, 1)}>Full page</Button>
          </div>
          <p>Region {box.join(", ")} / 1000</p>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Reading order"><Input type="number" min={1} max={999} value={order}
              onChange={e => { position(Number(e.target.value)); link(0); }} /></Field>
            <Field label="Flag below (%)"><Input type="number" min={1} max={100} value={threshold}
              onChange={e => limit(Number(e.target.value))} /></Field>
          </div>
          <Field label="Previous region"><select className={inputClass} value={previous} onChange={e => link(Number(e.target.value))}>
            <option value={0}>No linked region</option>
            {previousItems.map(i => <option key={i.id} value={i.id}>#{i.id} / page {i.page}, panel {i.order}</option>)}
          </select></Field>
          <p className="font-semibold">Local OCR</p>
          {data.local.map((engine, i) => <Button key={engine} variant="secondary" size="sm"
            onClick={() => write.mutate({ engine })}>{engine}{!i && " (suggested)"}</Button>)}
          {!data.local.length && <p>No local reader for this script. Check language packs or enter a reading.</p>}
          <p className="font-semibold">Vision models</p>
          {!data.routes.length && <p>Requires vision rights and an approved source model in Settings.</p>}
          {data.routes.map(r => <Button key={r.engine + r.model} size="sm" variant="secondary"
            onClick={() => {
              if (confirm("Send " + (previous ? "both linked crops" : "this crop") + " to " + r.engine + " / " +
                r.model + " for visual analysis? Estimated ceiling $" + r.cost / 1000000))
                write.mutate({ engine: r.engine, model: r.model });
            }}>{r.engine} / {r.model} / ${r.cost / 1000000}</Button>)}
        </div>
        <div className="space-y-2">
          <strong>Human reading</strong>
          <p>Leave text, translation and speakers empty for a silent panel. Save observations separately from interpretation.</p>
          {fields.map(k => <Field key={k} label={labels[k]}><Textarea rows={2} maxLength={4000} value={reading[k]}
            onChange={e => edit({ ...reading, [k]: e.target.value })} /></Field>)}
          <Field label="Confidence (%)"><Input type="number" min={0} max={100} value={reading.confidence}
            onChange={e => edit({ ...reading, confidence: Number(e.target.value) })} /></Field>
          <label className="block"><input type="checkbox" checked={unresolved}
            onChange={e => hold(e.target.checked)} /> Keep pending for an unknown speaker or disputed reading</label>
          <p>Low confidence and changed translations stay pending. Reopen a reading to resolve it.</p>
          <Button onClick={() => write.mutate({ engine: "manual" })}>Save reading</Button>
        </div>
      </div>
      {write.isPending && <p role="status">Processing region…</p>}
      {write.error && <p role="alert">{write.error.message} <button type="button" className="underline"
        onClick={() => { save(undefined); void query.refetch(); }}>Reload history</button></p>}
      <h3 className="font-semibold">Reading history / {items.length}</h3>
      <Field label="Search reading history"><Input type="search" value={search}
        onChange={e => find(e.target.value)} placeholder="Text, translation, speaker or visual notes" /></Field>
      <label className="block"><input type="checkbox" checked={onlyRegion}
        onChange={e => restrict(e.target.checked)} /> Only this region on page {page}</label>
      {!matches.length && (term || onlyRegion) && <p role="status">No matching readings.</p>}
      <div className="flex gap-3 overflow-x-auto pb-3">
        {[...matches].reverse().map(i => <article key={i.id} className="w-72 shrink-0 space-y-2 rounded-lg border border-rule p-3">
          <strong>#{i.id} / page {i.page}, panel {i.order}</strong>
          <p>{i.engine} {i.model} / {i.reading.confidence}% / {i.current ? i.status : "earlier version"}</p>
          {i.previous > 0 && <p>Follows #{i.previous}</p>}
          {(i.uncertain || i.conflict || i.stale) && <p className="text-warn">{i.uncertain && "Low confidence. "}
            {i.conflict && "Readings differ. "}{i.stale && "Earlier region changed."}</p>}
          {fields.map(k => i.reading[k] && <p key={k} className="whitespace-pre-wrap break-words"><b>{labels[k]}</b> {i.reading[k]}</p>)}
          {i.lines.length > 0 && <details><summary>OCR positions</summary>{i.lines.map((l,n) =>
            <p key={n}>{l.text} / {l.confidence}% / {l.box.join(", ")}</p>)}</details>}
          {i.page === page ? <Button variant="secondary" size="sm" onClick={() => region(i.box, i.order, i)}>Reopen region</Button>
            : <Button variant="secondary" size="sm" onClick={() => navigate(i.page)}>Go to page {i.page}</Button>}
          {i.current && i.engine !== "manual" && !i.uncertain && !i.conflict && i.status === "pending" &&
            <label className="block"><input type="checkbox" checked={selection.includes(i.id)}
              onChange={e => choose(e.target.checked ? [...selection, i.id] : selection.filter(n => n !== i.id))} /> Reviewed</label>}
        </article>)}
      </div>
      {!!selection.length && <Button onClick={() => write.mutate({ engine: "review" })}>Confirm selected readings</Button>}
    </>}
  </fieldset>;
}
