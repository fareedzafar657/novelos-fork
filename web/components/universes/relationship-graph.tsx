"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { Page, PageHeader } from "@/components/ui/page";
import { api } from "@/lib/api";
import { friendlyError } from "@/lib/errors";
import { historyUrl, useHistory, type Entry, type View } from "../write/speaker";

const control = "rounded-md border border-rule bg-paper px-2 py-1.5 max-w-full";
const panel = "rounded-xl border border-rule p-4 space-y-3";
const kinds = "observation read testimony belief suspicion misinformation bluff assumption intention trait value motivation experience conflict behavior stress recovery growth regression relationship correction retraction".split(" ");
const dimensions = "trust affection respect fear rivalry loyalty resentment obligation".split(" ");
const levels = ["medium","high","low"];
const options = (items: string[]) => items.map(v => <option key={v}>{v}</option>);
const edge = (a: Entry) => JSON.stringify([a.observer,a.audience,a.dimension,a.layer]);

function Add({data, save}: {data: View; save: (entry: Record<string,unknown>) => Promise<void>}) {
  const [kind,setKind] = useState(kinds[0]);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const change = ["growth","regression","correction","retraction","recovery"].includes(kind);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fields = Object.fromEntries([...new FormData(e.currentTarget)].filter(([,v]) => v));
    const source = data.entries.find(a => a.id === fields.source);
    setBusy(true);
    setError("");
    try {
      await save({...fields, kind, id: crypto.randomUUID(), approved: !!fields.approved, scene_only: !!fields.scene_only,
        text: source?.text ?? fields.text, score: fields.score === undefined ? undefined : Number(fields.score)});
    } catch (err) { setError(friendlyError(err)); }
    finally { setBusy(false); }
  }
  return <form className={panel} onSubmit={submit}>
    <h2 className="font-semibold">Add evidence at this event</h2>
    <fieldset disabled={busy} className="grid gap-3 text-sm sm:grid-cols-2 [&_label]:grid [&_label]:gap-1">
      <label>Observer<input required list="people" name="observer" maxLength={240} className={control}/></label>
      <label>Record type<select className={control} value={kind} onChange={e => setKind(e.target.value)}>{options(kinds)}</select></label>
      <label>{kind==="relationship" ? "Toward" : "Limit to listener (optional)"}
        <input required={kind==="relationship"} list="people" name="audience" className={control}/></label>
      {kind==="relationship" ? <>
        <label>Dimension<select className={control} name="dimension">{options(dimensions)}</select></label>
        <label>Layer<select className={control} name="layer">{options(["hidden","perceived","public"])}</select></label>
        <label>Strength (-5 to 5)<input className={control} type="number" name="score" min="-5" max="5" required/></label>
      </> : <label>Social setting<select className={control} name="setting">
        <option value="">Either</option>{options(["public","private"])}</select></label>}
      {kind==="stress" && <label>Recovery time<input required name="until" placeholder="0012-10-11T13:00" className={control}/></label>}
      {change && <label>Earlier record<select className={control} name="replaces" required>
        <option value="">Choose active record</option>
        {data.entries.filter(a => data.active.includes(a.id)).map(a =>
          <option key={a.id} value={a.id}>{a.observer} / {a.kind} / {a.text}</option>)}</select></label>}
      {kind==="testimony" && <label>Trust in source<select className={control} name="trust">{options(levels)}</select></label>}
      <label>Confidence<select className={control} name="confidence">{options(levels)}</select></label>
      {kind==="testimony" ? <label className="sm:col-span-2">Disclose this entire statement to the recipient
        <select name="source" required className={control}><option value="">Choose the witness or bluff</option>
          {data.entries.filter(a => data.active.includes(a.id) && ["observation","bluff"].includes(a.kind)).map(a =>
            <option key={a.id} value={a.id}>{a.observer} / {a.event} / {a.text}</option>)}</select></label> :
        <label className="sm:col-span-2">Character cue<input className={control} name="text" required maxLength={240}/></label>}
      <label className="sm:col-span-2">Evidence or turning point (author only)<input className={control} required name="evidence" maxLength={240}/></label>
    </fieldset>
    {["behavior","conflict","intention","motivation","assumption"].includes(kind) &&
      <label className="block text-sm"><input type="checkbox" name="scene_only"/> Only at this event</label>}
    {kind!=="retraction" && <label className="block text-sm"><input type="checkbox" name="approved" key={kind}/>
      {" "}Allow this cue in this observer&apos;s dialogue prompts. Hidden relationships stay private.</label>}
    <button disabled={busy} className={control+" text-gall font-semibold"}>Save record</button>
    {error && <p role="alert">{error}</p>}
  </form>;
}

function Graph({data, filter, focus, before}: {data:View; filter:string; focus:(name:string)=>void; before:string}) {
  const [dimension,setDimension]=useState("trust");
  const [layer,setLayer]=useState("");
  const rows=data.entries.filter(a => a.dimension===dimension && (!layer || a.layer===layer)
    && (!filter || a.observer===filter || a.audience===filter));
  const current=rows.filter(a => data.active.includes(a.id));
  const previous=rows.filter(a => data.previous.includes(a.id));
  const pairs=[...new Map([...previous,...current].map(a => [edge(a),a])).values()];
  return <section className={panel}>
    <h2 className="font-semibold">Directed relationships</h2>
    <div className="flex flex-wrap gap-2">
      <select aria-label="Graph dimension" className={control} value={dimension} onChange={e => setDimension(e.target.value)}>{options(dimensions)}</select>
      <select aria-label="Graph layer" className={control} value={layer} onChange={e => setLayer(e.target.value)}>
        <option value="">All layers</option>{options(["hidden","public","perceived"])}</select>
    </div>
    {!pairs.length && <p>No matching relationships at these events.</p>}
    <ul className="divide-y divide-rule">{pairs.map(a => {
      const old=previous.find(p => edge(p)===edge(a));
      const now=current.find(p => edge(p)===edge(a));
      return <li key={edge(a)} className="space-y-1 py-3">
        <div className="flex items-center gap-3 font-semibold">
          <button className="break-all text-gall underline" onClick={()=>focus(a.observer)}>{a.observer}</button>
          <span className="sr-only">toward</span>
          <svg className="h-5 min-w-8 flex-1" aria-hidden="true" viewBox="0 0 120 20" preserveAspectRatio="none">
            <path d="M0 10 H117 M109 4 L117 10 L109 16" stroke="currentColor" fill="none"
              strokeDasharray={now ? undefined : "4 3"} strokeWidth={1+Math.abs(now?.score ?? 0)*0.5}/>
          </svg>
          <button className="break-all text-gall underline" onClick={()=>focus(a.audience!)}>{a.audience}</button>
        </div>
        <p>{a.layer} {dimension} / {before && `${old?.score ?? "unknown"} to `}{now?.score ?? "unknown"}</p>
        <p className="text-sm">{a.text} / {a.evidence}</p>
      </li>;
    })}</ul>
  </section>;
}

export default function Characters({id}:{id:string}) {
  const [variant,setVariant]=useState("main");
  const [event,setEvent]=useState("");
  const [before,setBefore]=useState("");
  const [filter,setFilter]=useState("");
  const [all,setAll]=useState(false);
  const {data,error,refetch}=useHistory(id,variant,event,before);
  if (error) return <p role="alert">{friendlyError(error)}</p>;
  if (!data) return <p>Loading perspectives...</p>;
  const names=[...new Set(data.entries.map(a=>a.observer).concat(data.events.flatMap(e=>e.actor?[e.actor]:[])))].sort();
  const choices=data.events.map(e => <option key={e.id} value={e.id} disabled={!data.valid.includes(e.id)}>
    {e.earliest} / {e.label} ({e.id})</option>);
  const selected=data.events.find(e => e.id===event);
  const records=data.entries.filter(a=>(all || data.active.includes(a.id)) && (!filter || a.observer===filter));
  return <Page wide>
    <PageHeader eyebrow="Story" title="Perspectives" description="Trace what each character knows, feels and chooses to reveal."/>
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3 text-sm [&_label]:grid [&_label]:gap-1 [&_label]:max-w-full">
        <label>Timeline<select className={control} value={variant} onChange={e=>{
          setVariant(e.target.value);setBefore("");setEvent("");setFilter("");
        }}>{options(data.variants)}</select></label>
        <label>At event<select className={control} value={event} onChange={e=>setEvent(e.target.value)}>
          <option value="">Choose event</option>{choices}</select></label>
        <label>Compare from<select className={control} value={before} onChange={e=>setBefore(e.target.value)}>
          <option value="">No comparison</option>{choices}</select></label>
        <label>Observer<select className={control} value={filter} onChange={e=>setFilter(e.target.value)}>
          <option value="">Everyone</option>{options(names)}</select></label>
        <datalist id="people">{options(names)}</datalist>
        <Link className="text-gall underline" href={`/p/${id}/timeline`}>Edit timeline</Link>
      </div>
      {!data.valid.includes(event) ? <p>Choose a saved, dated event with resolved prerequisites and current scene links.</p> :
        <div className="grid items-start gap-4 xl:grid-cols-2">
          <div className="space-y-3">
            <p>{selected?.kind} / {selected?.actor} {selected?.about && "about "+selected.about}</p>
            <Add key={data.revision} data={data} save={async entry=>{
              await api.post(historyUrl(id),{variant,revision:data.revision,timeline_revision:data.timeline_revision,entry:{...entry,event}});
              await refetch();
            }}/>
          </div>
          <Graph data={data} filter={filter} focus={setFilter} before={before}/>
        </div>}
      <section className={panel}>
        <h2 className="font-semibold">Observer records</h2>
        <label><input type="checkbox" checked={all} onChange={e=>setAll(e.target.checked)}/> Include full history and records needing review</label>
        <ul className="divide-y divide-rule">{records.map(a=>{
          const scene=data.events.find(e=>e.id===a.event);
          const source=data.entries.find(s=>s.id===(a.source ?? a.replaces));
          return <li key={a.id} className="break-words py-3 text-sm">
            <strong>{a.observer} / {a.kind} {a.audience && "toward "+a.audience}</strong> / {a.text}
            <p>{scene?.earliest} / {scene?.label ?? a.event} {scene?.number &&
              <Link className="text-gall underline" href={`/p/${id}/write/${scene.number}`}>Chapter {scene.number}</Link>}</p>
            <p>{a.evidence} / {a.confidence} confidence / {a.approved && a.layer!=="hidden" ? "approved" : "author only"}
              {a.scene_only && " / this event only"} {a.setting && " / "+a.setting} {a.until && " until "+a.until} {a.dimension && ` / ${a.layer} ${a.dimension} ${a.score}`}</p>
            {source && <p>{a.source ? `Reported by ${source.observer}, ${a.trust} trust` : "Replaces"} / {source.text}</p>}
            {data.stale.includes(a.id) && <strong>Review changed evidence</strong>}
          </li>;
        })}</ul>
      </section>
    </div>
  </Page>;
}
