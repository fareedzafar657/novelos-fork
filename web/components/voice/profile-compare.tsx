"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { friendlyError } from "@/lib/errors";

type Part = "chapter"|"paragraph"|"scene";
type Chapter = {id:string;number:number;title:string;revision:number;counts:Record<Part,number>};
type Passage = {chapter:string;revision:number;unit:Part;index:number};
type Example = {sample?:string;passage?:Passage;weight:number};
type Settings = {scope:string;language:string;name:string;listener:string;context:string;
  instruction:string;mode:string;automatic:boolean;examples:Example[];muted:string[]};
type Version = {revision:number;at:string;reason:string;settings:Settings;weighted:number;unit:string;
  exceptions:{reason:string;passage:Passage}[];
  confidence:string;metrics:Record<string,number|null>;
  samples:{key:string;weight:number;weighted:number;weights:Record<string,number>;reason:string}[]};
type Layer = {id:string;revision:number;settings:Settings;versions:Version[];
  exceptions:{reason:string;passage:Passage}[]};
type Library = {profiles:Layer[];chapters:Chapter[];samples:{id:string;title:string}[];
  manuscript:string;feedback:{accepted:number;dismissed:number}};
type Result = {score:number|null;reason:string;start?:number;end?:number;exception?:string;
  rows:{axis:string;label:string;base:number|null;target:number|null;difference:number|null;advice:string}[]};
type Option = Pick<Settings,"scope"|"language"|"name"> & {id:string;revision:number};
const axes:Record<string,string>={rhythm:"Mean sentence length",diction:"Mean token length",
  dialogue:"Quoted paragraphs (%)",viewpoint:"First-person narration cues (%)"};
const base=(id:string)=>`/projects/${id}/voice/scopes`;
const input="min-w-0 max-w-full rounded-md border border-rule bg-paper px-2 py-1.5";
const button=input+" text-gall font-semibold disabled:opacity-50";
const panel="space-y-3 rounded-xl border border-rule p-4";
const grid="grid gap-3 sm:grid-cols-2 [&_label]:grid [&_label]:gap-1 [&_label]:min-w-0";
const label=(s:Pick<Settings,"name"|"scope"|"language">)=>`${s.language} / ${s.scope} / ${s.name}`;
const names=(xs:string[])=>xs.map(x=><option key={x}>{x}</option>);

function Readout({result}:{result:Result}) {
  return <div className="space-y-2">
    <p className="font-semibold">{result.score===null?"No score":`Similarity ${result.score}/100`}</p>
    <p>{result.reason}</p>
    {result.exception && <p>Intentional variation / {result.exception}</p>}
    <div className="overflow-auto"><table className="w-full text-left">
      <thead><tr><th>Measure</th><th>Profile</th><th>Target</th><th>Change</th></tr></thead>
      <tbody>{result.rows.map(r=><tr key={r.axis} className="border-t border-rule">
        <td className="py-2">{r.label}</td><td>{r.base??"—"}</td><td>{r.target??"—"}</td><td>{r.difference??"—"}</td>
      </tr>)}</tbody>
    </table></div>
    {result.rows.filter(r=>r.advice).map(r=><p key={r.axis}>{r.label} / {r.advice}</p>)}
  </div>;
}

function Evidence({layer,lib}:{layer:Layer;lib:Library}) {
  const [revision,setRevision]=useState(layer.revision);
  const v=layer.versions[revision-1];
  return <section className={panel}>
    <h3 className="font-semibold">Profile history</h3>
    <select aria-label="Inspect version" className={input} value={revision} onChange={e=>setRevision(+e.target.value)}>
      {[...layer.versions].reverse().map(item=><option key={item.revision} value={item.revision}>
        v{item.revision} / {item.reason} / {new Date(item.at).toLocaleString()}</option>)}
    </select>
    <p>{v.weighted} weighted {v.unit} / {v.confidence}</p>
    {v.confidence!=="descriptive" && <p>Fewer than 200 weighted units. Treat these observations as tentative.</p>}
    <dl>{Object.entries(v.metrics).map(([key,value])=><div key={key} className="flex justify-between gap-2 border-t border-rule py-1">
      <dt>{axes[key]}</dt><dd>{value??"Unavailable"}</dd></div>)}</dl>
    <p>{v.settings.context} {v.settings.instruction}</p>
    {v.exceptions.map(({reason,passage},i)=><p key={i}>
      Intentional variation / chapter {lib.chapters.find(c=>c.id===passage.chapter)?.number??"removed"}
      {passage.unit!=="chapter" && " / "+passage.unit+" "+(passage.index+1)} / {reason}
    </p>)}
    <details><summary className="cursor-pointer font-semibold">Sample weights ({v.samples.length})</summary>
      <p>Origin weight × sample weight. Counts below show characters.</p>
      {v.samples.map((row,i)=>{
        const ch=lib.chapters.find(c=>c.id===row.key);
        const example=v.settings.examples[i]?.passage;
        return <div key={i} className="border-t border-rule py-2">
          <strong>{ch?`Chapter ${ch.number}`:lib.samples.find(s=>s.id===row.key)?.title||"Removed sample"}
            {example && example.unit!=="chapter" && ` / ${example.unit} ${example.index+1}`}</strong>
          <p>Weight {row.weight} / {row.weighted} weighted {v.unit} {row.reason}</p>
          {Object.entries(row.weights).map(([name,n])=><p key={name}>{name} / {n}</p>)}
        </div>;
      })}
    </details>
  </section>;
}

function Compare({id,layer}:{id:string;layer:Layer}) {
  const [book,setBook]=useState(id);
  const [other,setOther]=useState("");
  const [version,setVersion]=useState(1);
  const [result,setResult]=useState<Result>();
  const [error,setError]=useState("");
  const projects=useQuery({queryKey:["voice-books"],queryFn:()=>api.get<{id:string;title:string}[]>("/projects")});
  const options=useQuery({queryKey:["voice-options",book,layer.id,layer.revision],gcTime:0,
    queryFn:()=>api.get<Option[]>(base(book)+"/options")});
  const selected=options.data?.find(o=>o.id===other);
  async function compare() {
    setError("");
    try {setResult(await api.post<Result>(base(id)+"/"+layer.id+"/compare",{
      revision:layer.revision,project:book,other,version}));}
    catch(err) {setError(friendlyError(err));}
  }
  return <section className={panel}>
    <h3 className="font-semibold">Compare profiles</h3>
    <div className="flex flex-wrap gap-2">
      <select aria-label="Comparison book" className={input} value={book} onChange={e=>{
        setBook(e.target.value);setOther("");setResult(undefined);
      }}>{projects.data?.map(p=><option key={p.id} value={p.id}>{p.title}</option>)}</select>
      <select aria-label="Comparison profile" className={input} value={other} onChange={e=>{
        setOther(e.target.value);setResult(undefined);
        setVersion(options.data?.find(o=>o.id===e.target.value)?.revision??1);
      }}><option value="">Choose profile</option>{options.data?.map(o=>
        <option key={o.id} value={o.id}>{label(o)}</option>)}</select>
      {selected && <select aria-label="Comparison version" className={input} value={version}
        onChange={e=>{setVersion(+e.target.value);setResult(undefined);}}>
        {Array.from({length:selected.revision},(_,i)=><option key={i} value={i+1}>v{i+1}</option>)}</select>}
      <button disabled={!selected} className={button} onClick={()=>void compare()}>Compare versions</button>
    </div>
    {result && <Readout result={result}/>}
    {(error||projects.error||options.error) && <p role="alert">{error||friendlyError(projects.error||options.error)}</p>}
  </section>;
}

function Editor({id,lib,layer,refresh}:{id:string;lib:Library;layer?:Layer;refresh:(key:string)=>Promise<void>}) {
  const [form,setForm]=useState<Settings>(layer?.settings??{scope:"project",language:lib.manuscript,name:"",listener:"",
    context:"",instruction:"",mode:"review",automatic:false,examples:[],muted:[]});
  const [sample,setSample]=useState("");
  const [chapter,setChapter]=useState("");
  const [unit,setUnit]=useState<Part>("chapter");
  const [index,setIndex]=useState(0);
  const [weight,setWeight]=useState(1);
  const [note,setNote]=useState("");
  const [result,setResult]=useState<Result>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const ch=lib.chapters.find(c=>c.id===chapter);
  const passage=ch?{chapter,unit,index,revision:ch.revision}:undefined;
  const change=(patch:Partial<Settings>)=>setForm({...form,...patch});
  const root=base(id);
  const url=root+"/"+layer?.id;
  function clear(){setResult(undefined);setNote("");}
  async function run(action:"save"|"reset"|"review"|"exception") {
    if(action==="reset" && !window.confirm("Delete this profile and its version history? Other profiles remain unchanged.")) return;
    setBusy(true);setError("");
    const revision=layer?.revision??0;
    try {
      if(action==="save") {
        const saved=await api.post<Layer>(root,{id:layer?.id,revision,settings:form});
        await refresh(saved.id);
      } else if(action==="reset") {
        await api.post(url+"/reset",{revision});
        await refresh("");
      } else if(action==="review") {
        const response=await api.post<Result>(url+"/review",{revision,passage});
        setResult(response);setNote(response.exception||"");
      } else {
        await api.post(url+"/exception",{revision,passage,reason:note});
        await refresh(layer!.id);
      }
    } catch(err) {setError(friendlyError(err));}
    finally {setBusy(false);}
  }
  function add() {
    if(!sample && !passage) return;
    change({examples:[...form.examples,sample?{sample,weight}:{passage,weight}]});
    setSample("");setWeight(1);
  }
  return <fieldset disabled={busy} className="min-w-0 space-y-4">
    <div className={panel}>
      <h3 className="font-semibold">{layer?"Edit profile":"New profile"}</h3>
      <div className={grid}>
        <label>Scope<select value={form.scope} className={input} disabled={!!layer} onChange={e=>change({
          scope:e.target.value,automatic:false,listener:"",mode:"review"})}>
          {names(["author","project","narrator","character","scene"])}</select></label>
        <label>Language code<input className={input} disabled={!!layer} value={form.language} onChange={e=>change({language:e.target.value})}/></label>
        <label>Profile name<input className={input} disabled={!!layer} value={form.name} placeholder="Exact POV or speaker for named voices"
          onChange={e=>change({name:e.target.value})}/></label>
        {form.scope==="character" && <label>Listener (optional)<input className={input} disabled={!!layer}
          value={form.listener} onChange={e=>change({listener:e.target.value})}/></label>}
        <label>Context<input className={input} placeholder="Period, purpose or register"
          value={form.context} onChange={e=>change({context:e.target.value})}/></label>
        <label>Style guidance<select className={input} value={form.mode} onChange={e=>change({mode:e.target.value})}>
          <option value="review">Review only</option><option value="off">Off</option>
          {form.scope!=="scene" && <option value="guide">Send my instruction to matching agents</option>}</select></label>
      </div>
      <label className="block">Author instruction<textarea className={input+" block w-full"} rows={2} maxLength={600}
        value={form.instruction} onChange={e=>change({instruction:e.target.value})}/></label>
      <p>Author and project instructions apply to this book only. Narrator names match chapter POV. Character instructions match the dialogue speaker and optional listener. Scene profiles stay local.</p>
      <div className="flex flex-wrap gap-3">Include in similarity
        {Object.keys(axes).map(k=><label key={k}><input type="checkbox" checked={!form.muted.includes(k)} onChange={()=>
          change({muted:form.muted.includes(k)?form.muted.filter(x=>x!==k):[...form.muted,k]})}/> {k}</label>)}
      </div>
      {["author","project","narrator"].includes(form.scope) && <label className="block">
        <input type="checkbox" checked={form.automatic} disabled={!!form.examples.length}
          onChange={e=>change({automatic:e.target.checked})}/> Automatically analyze eligible human prose in this book</label>}
      {!form.automatic && <>
        <p>Choose your own samples or saved passages. Weight ranges from 0.01 to 1. Authorship exclusions still apply.</p>
        <select className={input} aria-label="Writing sample" value={sample} onChange={e=>setSample(e.target.value)}>
          <option value="">Use passage below</option>
          {lib.samples.map(s=><option value={s.id} key={s.id}>{s.title}</option>)}
        </select>
        <ul>{form.examples.map((ex,i)=>{
          const c=lib.chapters.find(row=>row.id===ex.passage?.chapter);
          return <li className="flex flex-wrap items-center gap-2 py-1" key={i}>
            {ex.passage?`Chapter ${c?.number??"removed"} / ${ex.passage.unit} ${ex.passage.index+1}${c?.revision!==ex.passage.revision?" (reselect before saving)":""}`:
             lib.samples.find(row=>row.id===ex.sample)?.title||"Removed sample"} × {ex.weight}
            <button className={button} onClick={()=>change({examples:form.examples.filter((_,n)=>n!==i)})}>Remove from profile</button>
          </li>;
        })}</ul>
      </>}
      <div className="flex flex-wrap gap-2">
        <select aria-label="Saved chapter" className={input} value={chapter} onChange={e=>{setChapter(e.target.value);setIndex(0);clear();}}>
          <option value="">Choose chapter</option>{lib.chapters.map(c=><option value={c.id} key={c.id}>{c.number} / {c.title}</option>)}
        </select>
        <select aria-label="Passage type" className={input} value={unit} onChange={e=>{setUnit(e.target.value as Part);setIndex(0);clear();}}>
          {names(["chapter","scene","paragraph"])}</select>
        {ch && unit!=="chapter" && <select aria-label="Passage number" className={input} value={index}
          onChange={e=>{setIndex(+e.target.value);clear();}}>
          {Array.from({length:ch.counts[unit]},(_,i)=><option key={i} value={i}>{i+1}</option>)}</select>}
      </div>
      {!form.automatic && <div className="flex flex-wrap gap-2">
        <label>Sample weight <input className={input} type="number" min="0.01" max="1" step="0.01"
          value={weight} onChange={e=>setWeight(+e.target.value)}/></label>
        <button disabled={(!sample&&!passage)||weight<0.01||weight>1} className={button} onClick={add}>Add to profile</button>
      </div>}
      <div className="flex flex-wrap gap-2">
        <button className={button} disabled={!form.name.trim()} onClick={()=>void run("save")}>Save profile version</button>
        {layer && <button className={button} onClick={()=>void run("reset")}>Reset this profile</button>}
        {layer && ch && <button className={button} onClick={()=>void run("review")}>Check against saved profile</button>}
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
    {layer && result && ch && <section className={panel}>
      <Readout result={result}/>
      {result.rows.some(r=>r.advice) && <details>
        <summary className="cursor-pointer font-semibold">Prepare a revision request</summary>
        <p>Copy this direction into Revision mode for the reviewed passage. Review the wording before accepting changes.</p>
        <textarea aria-label="Suggested revision request" className={input+" w-full"} readOnly rows={4}
          onFocus={e=>e.target.select()}
          value={["Offer alternative wording while preserving meaning and viewpoint.",
            ...result.rows.filter(r=>r.advice).map(r=>r.advice)].join(" ")}/>
      </details>}
      <label className="block">Intentional variation<input className={input+" block w-full"} value={note}
        placeholder="Why this passage differs" onChange={e=>setNote(e.target.value)}/></label>
      <button className={button} disabled={!note.trim()&&!result.exception} onClick={()=>void run("exception")}>
        {note.trim()?"Save passage exception":"Remove exception"}</button>
      <Link className="ml-2 text-gall underline" href={`/p/${id}/write/${ch.number}`}>Open chapter to revise</Link>
    </section>}
  </fieldset>;
}

function Workspace({id}:{id:string}) {
  const [key,setKey]=useState("");
  const {data,error,refetch}=useQuery({queryKey:["voice-scopes",id],gcTime:0,refetchOnWindowFocus:false,
    queryFn:()=>api.post<Library>(base(id)+"/sync",{})});
  if(error) return <p role="alert">{friendlyError(error)}</p>;
  if(!data) return <p>Checking eligible passages…</p>;
  const layer=data.profiles.find(p=>p.id===key);
  async function refresh(next:string){await refetch({throwOnError:true});setKey(next);}
  return <div className="space-y-3 py-3 text-sm">
    <div className="flex flex-wrap items-center gap-2">
      <select aria-label="Style profile" className={input} value={key} onChange={e=>setKey(e.target.value)}>
        <option value="">New profile</option>
        {data.profiles.map(p=><option key={p.id} value={p.id}>{label(p.settings)} {p.settings.listener} / v{p.revision}</option>)}
      </select>
      <button className={button} onClick={()=>void refetch()}>Refresh measurements</button>
    </div>
    <p>Voice edits in this book / {data.feedback.accepted} accepted, {data.feedback.dismissed} dismissed.
      Decisions are context only. Rejected text never trains profiles.</p>
    <div className="grid items-start gap-3 xl:grid-cols-2" key={key+":"+layer?.revision}>
      <Editor id={id} lib={data} layer={layer} refresh={refresh}/>
      {layer && <div className="min-w-0 space-y-3"><Evidence layer={layer} lib={data}/><Compare layer={layer} id={id}/></div>}
    </div>
  </div>;
}

export function ProfileCompare({id}:{id:string}) {
  const [open,setOpen]=useState(false);
  return <section className="mt-5 rounded-xl border border-rule p-4">
    <button className="font-semibold text-gall" aria-expanded={open} onClick={()=>setOpen(!open)}>Scoped style profiles</button>
    {open && <Workspace id={id}/>}
  </section>;
}
