"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { MergeReview } from "./merge-review";
import { useState } from "react";
import { Page, PageHeader } from "@/components/ui/page";
import { api } from "@/lib/api";
import { friendlyError } from "@/lib/errors";
import { useHistory, type View } from "@/components/write/speaker";

type Point = {event?: string; chapter?: string; scene?: string};
type Proposal = {title: string; variant: string; point: Point; release_id: string | null;
  revision: number; perspective_revision: number; alternative: string | null; withdraw: string[]; selected: string[] | null};
type Family = {release_id: string | null; origin?: {id: string; proposal: Proposal; confirmation: string};
  children: {id: string; title: string; point: Point; release_id: string | null}[]};
type Chapter = {id: string; title: string; number: number; blocks: string[]};
type Check = {review?: string[]; status?: string; reason?: string; guaranteed?: boolean; relationship?: string;
  evidence?: string[]; window?: string[]; arrival?: string[]; checks?: Record<string,Check>};
type Effect = {fields: Record<string,[unknown,unknown]>; key: string; label: string; chapter?: string; scene?: string; depth: number | null;
  before: Check; after: Check; causes: string[]; removed: boolean};
type Preview = {confirmation: string; effects: Effect[]; choices: Record<string,{before: unknown; after: unknown}>;
  chapters: number; memories: number; protected: boolean};

const box="rounded-xl border border-rule p-4 space-y-3";
const input="max-w-full rounded-md border border-rule bg-paper px-2 py-1.5";
const action=input+" text-gall font-semibold disabled:opacity-50";
const path=(id:string)=>`/projects/${id}/branches`;
const pointName=(p:Point)=>p.event || p.scene || p.chapter;
const toggle=(items:string[], k:string)=>items.includes(k) ? items.filter(x=>x!==k) : [...items,k];

function Outcome({value}: {value:Check}) {
  return <div className="min-w-0 space-y-1 break-words">
    <strong>{value.status || "No timing check"}</strong>
    <p>{(value.arrival ?? value.window)?.join(" to ")}</p>
    {value.relationship && <p>{value.relationship}</p>}
    <p>{value.reason}</p>
    {value.review?.length && <p className="font-semibold">Review disputed capability / {value.review.join(", ")}</p>}
    {Object.entries(value.checks ?? {}).map(([key,c])=>
      <p className="border-t border-rule py-1" key={key}>
        <strong>{isNaN(Number(key)) ? key : "Prerequisite"} / {c.status}</strong>
        {c.guaranteed===false && c.status==="possible" && " for some times only"}<br/>{c.reason}
      </p>)}
    {value.evidence?.length ? <p className="text-xs">{value.evidence.join(" / ")}</p> : null}
  </div>;
}

function display(value: unknown): string {
  if (value === null || value === undefined) return "Absent";
  if (Array.isArray(value)) return value.map(display).join(", ") || "None";
  if (typeof value === "object") return Object.entries(value).map(([k,v])=>k+" / "+display(v)).join(", ");
  return String(value);
}

function Changes({id,rows,chapters,scope}: {id:string; rows:Effect[]; chapters:Chapter[];scope:string}) {
  const [filter,setFilter]=useState("Affected");
  const [search,setSearch]=useState("");
  const filtered=rows.filter(r=> (filter==="All" || (filter==="Unaffected" ? r.depth===null : r.depth!==null))
    && (r.key+" "+r.label).toLowerCase().includes(search.trim().toLowerCase()));
  return <section className={box}>
    <h2 className="font-display text-2xl">Impact comparison</h2>
    <p>Timing establishes feasibility only. Review actual attendance, independent evidence and later scenes before changing prose.</p>
    <div className="flex flex-wrap items-center gap-2">
      <select className={input} aria-label="Impact filter" value={filter} onChange={e=>setFilter(e.target.value)}>
        <option>Affected</option><option>Unaffected</option><option>All</option></select>
      <input className={input} aria-label="Find impact" placeholder="Find event or character" value={search} onChange={e=>setSearch(e.target.value)}/>
      <span>{filtered.length} of {rows.length} records</span>
    </div>
    <ol className="border-l-2 border-rule pl-3">
      {filtered.map(r=>{
        const chapter=chapters.find(c=>c.id===r.chapter);
        return <li key={r.key} id={scope+r.key} className="relative border-b border-rule py-3 text-sm">
          <span className="absolute -left-[19px] top-5 size-3 rounded-full bg-gall"/>
          <details open={r.depth===0 || r.removed}>
            <summary className="cursor-pointer break-words font-semibold">
              {r.depth===null?"Unchanged":r.depth===0?"Direct":`Step ${r.depth}`} / {r.label} / {r.key}
              {r.removed?" / removed":r.after.status && " / "+r.after.status}
            </summary>
            <div className="my-2 flex flex-wrap gap-2">
              {r.causes.map(k=><a className="text-gall underline" key={k} href={"#"+scope+k}
                onClick={()=>{setSearch("");setFilter("All");}}>From {k}</a>)}
              {chapter && <Link className="text-gall underline" href={`/p/${id}/write/${chapter.number}`}>
                Chapter {chapter.number} {r.scene}</Link>}
            </div>
            {Object.entries(r.fields).map(([name,[old,next]])=>
              <p className="break-words py-1" key={name}><strong>{name}</strong> / {display(old)} to {display(next)}</p>)}
            <div className="grid gap-3 sm:grid-cols-2">
              <div><p className="label">Base</p><Outcome value={r.before}/></div>
              <div><p className="label">Branch</p>{r.removed ? "Removed" : <Outcome value={r.after}/>}</div>
            </div>
          </details>
        </li>;
      })}
    </ol>
  </section>;
}

function Scenario({id,history,chapters,variant,release}: {
  id:string; history:View; chapters:Chapter[]; variant:string; release:string|null;
}) {
  const [title,setTitle]=useState("");
  const [point,setPoint]=useState("");
  const [scene,setScene]=useState("");
  const [other,setOther]=useState("");
  const [withdraw,setWithdraw]=useState<string[]>([]);
  const [selected,setSelected]=useState<string[]|null>(null);
  const [preview,setPreview]=useState<Preview>();
  const [approved,setApproved]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [kind,key]=point.split("/");
  const chapter=chapters.find(c=>kind==="chapter" && c.id===key);
  const proposal:Proposal={title,variant,release_id:release,revision:history.timeline_revision,
    perspective_revision:history.revision,alternative:other||null,selected,withdraw,
    point:chapter?{chapter:key,scene:scene||undefined}:{event:key}};
  const stamp=JSON.stringify(proposal);
  const fresh=preview && approved===stamp;
  async function run(save:boolean) {
    setBusy(true); setError("");
    try {
      if(save && fresh) {
        const child=await api.post<{id:string}>(path(id),{proposal,confirmation:preview.confirmation});
        window.location.assign(`/p/${child.id}/branches`);
      } else {
        setApproved("");
        const next=await api.post<Preview>(path(id)+"/preview",proposal);
        setPreview(next);
        setApproved(stamp);
      }
    } catch(err) {setApproved("");setError(friendlyError(err));}
    finally {setBusy(false);}
  }
  return <>
    <fieldset className={box} disabled={busy}>
      <div className="grid gap-3 text-sm sm:grid-cols-2 [&_label]:grid [&_label]:min-w-0 [&_label]:gap-1">
        <label>Branch title<input className={input} value={title} maxLength={240} onChange={e=>setTitle(e.target.value)}/></label>
        <label>Fork point<select className={input} value={point} onChange={e=>{setPoint(e.target.value);setScene("");}}>
          <option value="">Choose chapter or event</option>
          {chapters.map(c=><option key={c.id} value={"chapter/"+c.id}>Chapter {c.number} / {c.title}</option>)}
          {history.events.map(e=><option key={e.id} value={"event/"+e.id}>{e.earliest} / {e.label}</option>)}
        </select></label>
        {chapter && <label>Scene<select className={input} value={scene} onChange={e=>setScene(e.target.value)}>
          <option value="">Whole chapter</option>{chapter.blocks.map(b=><option key={b}>{b}</option>)}</select></label>}
        <label>Alternative timeline<select className={input} value={other} onChange={e=>{
          setOther(e.target.value);setSelected(null);setPreview(undefined);
        }}><option value="">Keep base timeline</option>
          {history.variants.filter(v=>v!==variant).map(v=><option key={v}>{v}</option>)}</select></label>
      </div>
      <p className="text-sm">The fork point marks the divergence. The full draft stays available for revision.
        {" "}<Link className="text-gall underline" href={`/p/${id}/timeline`}>Save alternatives in Timeline</Link>.
        Only the base supplies character records.</p>
      {!!history.entries.length && <details><summary className="cursor-pointer">Withdraw evidence ({withdraw.length})</summary>
        <p>Dependent reports and changes will also be removed in this branch.</p>
        {history.entries.map(a=><label className="block" key={a.id}><input type="checkbox" checked={withdraw.includes(a.id)}
          onChange={()=>setWithdraw(toggle(withdraw,a.id))}/> {a.observer} / {a.kind} / {a.event} / {a.text}</label>)}</details>}
      {preview && !!Object.keys(preview.choices).length && <div>
        <h3 className="font-semibold">Select changes to keep</h3>
        {Object.entries(preview.choices).map(([k,c])=><div key={k} className="my-1 flex flex-wrap gap-3">
          <label><input type="checkbox" checked={selected===null||selected.includes(k)}
            onChange={()=>setSelected(toggle(selected??Object.keys(preview.choices),k))}/> {k}</label>
          <details className="min-w-0"><summary className="cursor-pointer">Compare fields</summary>
            <p className="break-words text-xs">Base / {display(c.before)}</p>
            <p className="break-words text-xs">Alternative / {display(c.after)}</p></details>
        </div>)}
      </div>}
      <div className="flex flex-wrap gap-2">
        <button className={action} disabled={!title.trim()||!key} onClick={()=>void run(false)}>Preview impact</button>
        {preview && <button className={input} onClick={()=>{
          setPreview(undefined);setWithdraw([]);setSelected(null);setOther("");setApproved("");setError("");
        }}>Discard preview</button>}
      </div>
      {error && <p role="alert">{error}</p>}
      {preview && !fresh && <p role="status">Preview again to review the current selection.</p>}
      {fresh && <>
        <p>{preview.chapters} chapters and {preview.memories} shared story memories. New agent permissions.
          No private reading history. {preview.protected && "Protected book."}</p>
        <button className={action} onClick={()=>void run(true)}>Save as branch</button>
      </>}
    </fieldset>
    {fresh && <Changes scope="preview-" rows={preview.effects} chapters={chapters} id={id}/>}
  </>;
}

function Origin({id,origin,chapters}:{id:string;origin:NonNullable<Family["origin"]>;chapters:Chapter[]}) {
  const [open,setOpen]=useState(false);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const {data,error:failure}=useQuery({queryKey:["branchComparison",id],enabled:open,gcTime:0,
    queryFn:()=>api.get<{effects:Effect[]}>(path(id)+"/comparison")});
  async function finish(discard:boolean) {
    if(!window.confirm(discard?"Move this entire branch book to the Library recycle bin?":"Remove ancestry and keep this book independently? This cannot be undone.")) return;
    setBusy(true);
    try {
      await api.post(path(id)+(discard?"/discard":"/detach"),{confirmation:origin.confirmation});
      window.location.assign(discard?"/":`/p/${id}`);
    } catch(err) {setError(friendlyError(err));setBusy(false);}
  }
  return <section className={box}>
    <p>Forked from <Link className="text-gall underline" href={`/p/${origin.id}/branches`}>parent book</Link>
      {" "}at {pointName(origin.proposal.point)} / {origin.proposal.variant} / {origin.proposal.release_id||"Standalone"}</p>
    <div className="flex flex-wrap gap-2">
      <button className={action} onClick={()=>setOpen(!open)}>{open?"Hide comparison":"Compare with fork point"}</button>
      <button className={input} disabled={busy} onClick={()=>void finish(false)}>Detach book</button>
      <button className={input} disabled={busy} onClick={()=>void finish(true)}>Recycle branch</button>
    </div>
    {(error||failure) && <p role="alert">{error||friendlyError(failure)}</p>}
    {open && data && <Changes scope="saved-" id={id} rows={data.effects} chapters={chapters}/>}
  </section>;
}

export default function Branches({id}:{id:string}) {
  const [variant,setVariant]=useState("main");
  const history=useHistory(id,variant);
  const {data,error}=useQuery({queryKey:["branchFamily",id],gcTime:0,refetchOnWindowFocus:false,
    queryFn:()=>Promise.all([api.get<Family>(path(id)),api.get<{chapters:Chapter[]}>(`/projects/${id}/timeline`)])});
  if(error||history.error) return <p role="alert">{friendlyError(error||history.error)}</p>;
  if(!data||!history.data) return <p>Loading branches...</p>;
  const [family,{chapters}]=data;
  return <Page wide>
    <PageHeader eyebrow="Manuscript" title="Branches" description="Explore a change, trace its effects and keep the original book intact."/>
    <div className="space-y-4">
      {family.origin && <Origin id={id} origin={family.origin} chapters={chapters}/>}
      {!!family.children.length && <section className={box}>
        <h2 className="font-semibold">Saved branches</h2>
        {family.children.map(c=><Link className="block text-gall underline" key={c.id} href={`/p/${c.id}/branches`}>
          {c.title} / {pointName(c.point)} / {c.release_id||"Standalone"}</Link>)}
      </section>}
      <MergeReview id={id} branches={family.children}/>
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-display text-2xl">New scenario</h2>
        <label>Base timeline <select className={input} value={variant} onChange={e=>setVariant(e.target.value)}>
          {history.data.variants.map(v=><option key={v}>{v}</option>)}</select></label>
        <p>Release / {family.release_id||"Standalone"}</p>
      </div>
      <Scenario key={variant} id={id} history={history.data} variant={variant} release={family.release_id} chapters={chapters}/>
    </div>
  </Page>;
}
