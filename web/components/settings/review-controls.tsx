"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import { useHydrated } from "@/lib/use-hydrated";
import { friendlyError } from "@/lib/errors";

const root=(id:string)=>`/projects/${id}/manuscript-review`;
const field="max-w-full rounded-md border border-rule bg-paper px-2 py-1.5";
const btn=field+" font-semibold text-gall disabled:opacity-50";
const group="flex flex-wrap items-center gap-3";
const card="space-y-3 rounded-xl border border-rule p-4";
const triggers=["manual","realtime","background","scheduled","scene","chapter","preview"];
type Rule={enabled:boolean;sensitivity:string;seconds:number;triggers:string[]};
type Turn={speaker:string;listener:string;era:string;setting:string;paragraph:number;baseline:boolean;intent:string;chapter:string;revision:number};
type Entry=Turn & {number:number;words:number;rhythm:number;formal:number;direct:number;humor:number;emotion:number};
type Report={deferred?:boolean;fingerprint?:string;complete:boolean;ran:string[];skipped:string[];checks:Record<string,{
  trigger:string;at:number;failed:boolean;covered:number[];turns:Entry[];
  skipped:{chapter:number;reason:string}[];findings:{chapter:number|null;message:string}[]
}>};
const criteria = {
  voice: "Voice", motivation: "Motivation", emotion: "Emotional credibility",
  dialogue: "Dialogue", pacing: "Pacing", setup: "Setup", payoff: "Payoff",
};
type Choice = {
  chapter: string; versions: string[]; preference: string; reason: string; edits: string;
  setting?: string; phase?: string; criteria?: Record<string, string>; origins?: string[][];
  false_alarms?: number | null; editing_seconds?: number | null;
};
type Book={fingerprint:string;serial:number;stale:boolean;rules:Record<string,Rule>;turns:Turn[];
  chapters:{id:string;revision:number;number:number;title:string;scene:number;paragraph:number}[];
  report:Report|null;choices:Choice[]};
const options=(values:string[])=>values.map(x=><option key={x}>{x}</option>);
function useTiming(id:string){
  return useQuery({queryKey:["review-timing",id],queryFn:()=>api.get<Record<string,number>>(root(id)+"/timing"),staleTime:30000});
}

export function useReviewClock(id:string){
  const saved=useRef<()=>void>(()=>{});
  const {data}=useTiming(id);
  const client=useQueryClient();
  useEffect(()=>{
    if(!data)return;
    let stopped=false;
    const timers=["scheduled","background","realtime"].filter(t=>data[t]).map(trigger=>{
      let running=false;
      let pending=true;
      if(trigger==="realtime")saved.current=()=>{pending=true;void tick();};
      async function tick(){
        if(running||stopped||(trigger==="realtime"&&!pending))return;
        pending=false;
        running=true;
        try {
          const r=await api.post<Report>(root(id)+"/run",{trigger});
          if(r.deferred)pending=true;
          if(!stopped && r.ran.length)void client.invalidateQueries({queryKey:["review-book",id]});
        }catch{
          pending=true;
          if(!stopped)void client.invalidateQueries({queryKey:["review-book",id]});
        }finally{running=false;}
      }
      void tick();
      return setInterval(tick,data[trigger]*1000+100);
    });
    return ()=>{stopped=true;saved.current=()=>{};timers.forEach(clearInterval);};
  },[id,data,client]);
  return ()=>{
    void client.invalidateQueries({queryKey:["review-book",id]});
    saved.current();
  };
}

function Results({id,report,preview=false}:{id:string;report:Report;preview?:boolean}){
  return <section className={card}>
    <h3 className="font-semibold">{preview?"Proposal review":report.complete?"All chapters covered":"Partial coverage"}</h3>
    {!!report.skipped.length && <p>Checks without coverage / {report.skipped.join(", ")}</p>}
    {Object.entries(report.checks).map(([name,r])=><div className="space-y-1 border-t border-rule pt-2" key={name}>
      <p><strong className="capitalize">{name}</strong> · {r.trigger} · {new Date(r.at*1000).toLocaleString()} · {r.failed?"Failed":r.findings.length+" findings"}</p>
      <p>Chapters reviewed / {r.covered.join(", ")||"None"}</p>
      {r.skipped.map(s=><p key={s.chapter}>Skipped chapter {s.chapter} / {s.reason}</p>)}
      {r.findings.map((f,i)=><p key={i}>{f.chapter && <Link className="font-semibold underline" href={`/p/${id}/write/${f.chapter}`}>Ch {f.chapter}</Link>} {f.message}</p>)}
      {!!r.turns.length && <div className="overflow-auto"><table className="w-full text-left [&_td]:pr-4">
        <thead><tr>{["Speaker / listener","Era","Setting","Ch / ¶","Words","Words per sentence","Address","? / !","Humor","Feeling","Intent"].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{r.turns.map((t,i)=><tr key={i}><td>{t.speaker} / {t.listener}</td><td>{t.era}</td><td>{t.setting}</td>
          <td>{t.number} / {t.paragraph}</td><td>{t.words}</td><td>{t.rhythm}</td><td>{t.formal}</td><td>{t.direct}</td><td>{t.humor}</td><td>{t.emotion}</td><td>{t.intent}</td></tr>)}</tbody>
      </table></div>}
    </div>)}
  </section>;
}

export function useProposalReview(id:string,chapter:string,proposal?:string,anchor?:{revision:number;start:number;end:number}){
  const timing=useTiming(id);
  const enabled=!!(proposal&&anchor&&timing.data?.preview);
  const result=useQuery({queryKey:["proposal-review",id,chapter,anchor,proposal],gcTime:0,retry:false,
    enabled,queryFn:()=>api.post<Report>(root(id)+"/run",{trigger:"preview",chapter,proposal,...anchor})});
  const waiting=!!proposal && (timing.isPending || (enabled && result.isPending));
  const panel=waiting?<p>Checking proposal…</p>:proposal && (timing.error||enabled&&result.error)?
    <p role="alert">Review unavailable. This proposal is unchecked.</p>:
    enabled && result.data?<Results preview id={id} report={result.data}/>:null;
  return {waiting,panel};
}

function Blind({id,chapter,data,refresh}:{id:string;chapter:string;data:Book;refresh:()=>Promise<void>}){
  const [pair,setPair]=useState<{id:string;text:string}[]>([]);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const url=root(id)+"/blind/"+chapter;
  async function run(form?:FormData){
    if(busy)return;
    setBusy(true);
    setError("");
    try{
      if(!form){setPair(await api.get(url));return;}
      const count=(name:string)=>form.get(name) ? Number(form.get(name)) : null;
      await api.post(url,{
        versions:pair.map(v=>v.id),preference:form.get("preference"),reason:form.get("reason"),edits:form.get("edits"),
        criteria:Object.fromEntries(Object.keys(criteria).filter(k=>form.get(k)).map(k=>[k,form.get(k)])),
        setting:form.get("setting")||null,phase:form.get("phase")||null,
        false_alarms:count("alarms"),editing_seconds:count("seconds"),
      });
      setPair([]);await refresh();
    }catch(e){setError(friendlyError(e));}finally{setBusy(false);}
  }
  return <details className={card}><summary className="cursor-pointer font-semibold">Blind comparison</summary>
    <p>Compare two saved versions of the selected chapter for voice and emotional credibility.</p>
    {!pair.length && <button className={btn} disabled={busy} onClick={()=>void run()}>Draw anonymous versions</button>}
    {!!pair.length && <form className="space-y-3" onSubmit={e=>{
      e.preventDefault();
      void run(new FormData(e.currentTarget));
    }}>
      <div className="grid gap-3 md:grid-cols-2">{pair.map((v,i)=><section key={v.id} className={card}>
        <strong>{i?"B":"A"}</strong><p className="max-h-72 overflow-auto whitespace-pre-wrap">{v.text}</p>
      </section>)}</div>
      <fieldset disabled={busy} className="space-y-3">
        <legend>Optional review details</legend>
        <div className={group}>
          <label>Exchange <select name="setting" className={field}><option value="">Unspecified</option>{options(["public","private"])}</select></label>
          <label>Branch merge <select name="phase" className={field}><option value="">Unspecified</option>{options(["before","after"])}</select></label>
        </div>
        <div className="grid gap-2 sm:grid-cols-2">
          {Object.entries(criteria).map(([key,label])=><label key={key} className="flex items-center justify-between gap-2">
            {label} <select className={field} name={key}><option value="">Not rated</option>{options(["A","B","tie"])}</select>
          </label>)}
        </div>
        <div className={group}>
          <label>False alarms <input type="number" className={field+" w-24"} name="alarms" min={0}/></label>
          <label>Editing time in seconds <input type="number" className={field+" w-28"} name="seconds" min={0}/></label>
          <input className={field} placeholder="Edits needed" aria-label="Edits needed" name="edits" maxLength={2000}/>
        </div>
        <div className={group}>
          <label>Preference <select required className={field} name="preference"><option value="">Choose</option>{options(["A","B","tie"])}</select></label>
          <input className={field} placeholder="Why this version?" aria-label="Preference reason" name="reason" required maxLength={240}/>
          <button className={btn} type="submit">Record preference</button>
          <button className={btn} type="button" onClick={()=>setPair([])}>Discard comparison</button>
        </div>
      </fieldset>
    </form>}
    {error && <p role="alert">{error}</p>}
    {!pair.length && data.choices.filter(c=>c.chapter===chapter).map((c,i)=><div className={card} key={i}>
      <p>{[c.setting,c.phase && c.phase+" merge",c.preference,c.reason,c.edits].filter(Boolean).join(" · ")}</p>
      <p>{Object.entries(criteria).filter(([k])=>c.criteria?.[k]).map(([k,v])=>v+" "+c.criteria?.[k]).join(" · ")}</p>
      {c.false_alarms!=null && <p>False alarms {c.false_alarms}</p>}
      {c.editing_seconds!=null && <p>Editing time {c.editing_seconds} seconds</p>}
      {c.versions.map((v,j)=><p key={v}>{j?"B":"A"} · {c.origins?.[j]?.join(", ") || "Origin unavailable"} · {v}</p>)}
    </div>)}
  </details>;
}

function Controls({id,data,refresh}:{id:string;data:Book;refresh:()=>Promise<void>}){
  const [draft,setDraft]=useState<Pick<Book,"rules"|"turns"|"serial">>();
  const {rules,turns,serial}=draft??data;
  const [selected,setSelected]=useState("");
  const ch=data.chapters.find(c=>c.id===selected)??data.chapters[0];
  const [scene,setScene]=useState(1);
  const [error,setError]=useState("");
  const [local,setLocal]=useState<{report:Report;serial:number}>();
  const [busy,setBusy]=useState(false);
  const client=useQueryClient();
  function rule(key:string,patch:Partial<Rule>){
    setDraft({rules:{...rules,[key]:{...rules[key],...patch}},turns,serial});
  }
  function turn(i:number,patch?:Partial<Turn>){
    setDraft({rules,serial,turns:patch?turns.map((v,j)=>i===j?{...v,...patch}:v):turns.filter((_,j)=>i!==j)});
  }
  async function submit(trigger:string){
    setBusy(true);setError("");setLocal(undefined);
    try{
      if(trigger==="save"){
        await api.post(root(id)+"/configure",{serial,rules,turns});
        setDraft(undefined);
        await client.invalidateQueries({queryKey:["review-timing",id]});
      }else{
        const r=await api.post<Report>(root(id)+"/run",{trigger,chapter:ch?.id,revision:ch?.revision,scene});
        if(trigger!=="manual"||!r.ran.length)setLocal({report:r,serial:data.serial});
      }
      await refresh();
    }catch(e){setError(friendlyError(e));}finally{setBusy(false);}
  }
  return <fieldset disabled={busy} className="min-w-0 space-y-4 py-4 text-sm">
    <p>Runs locally while this book is open. Real-time and background checks use saved changes. Scheduled checks repeat even when unchanged. Frequency is in seconds. Preview checks run before accepting writing suggestions.</p>
    {Object.entries(rules).map(([name,r])=><div key={name} className="space-y-2 border-t border-rule pt-2">
      <div className={group}><label className="w-28 font-semibold capitalize"><input type="checkbox" checked={r.enabled} onChange={e=>rule(name,{enabled:e.target.checked})}/> {name}</label>
        <select className={field} aria-label={name+" sensitivity"} value={r.sensitivity} onChange={e=>rule(name,{sensitivity:e.target.value})}>{options(["low","normal","high"])}</select>
        <label><input className={field+" w-24"} aria-label={name+" frequency"} type="number" min={1} max={604800} value={r.seconds} onChange={e=>rule(name,{seconds:+e.target.value})}/> seconds</label></div>
      <div className={group}>{triggers.map(t=><label key={t}><input type="checkbox" aria-label={name+" "+t} disabled={!r.enabled} checked={r.triggers.includes(t)}
        onChange={e=>rule(name,{triggers:e.target.checked?[...r.triggers,t]:r.triggers.filter(v=>v!==t)})}/> {t}</label>)}</div>
    </div>)}
    {ch && <div className={group}>
      <select className={field} aria-label="Review chapter" value={ch.id} onChange={e=>{setSelected(e.target.value);setScene(1);setLocal(undefined);}}>
        {data.chapters.map(c=><option key={c.id} value={c.id}>{c.number} / {c.title}</option>)}</select>
      <label>Scene <input type="number" min={1} max={ch.scene} className={field+" w-20"} value={scene} onChange={e=>{setScene(+e.target.value);setLocal(undefined);}}/></label>
      <button className={btn} onClick={()=>setDraft({rules,serial,turns:[...turns,{chapter:ch.id,revision:ch.revision,speaker:"",listener:"",era:"",paragraph:1,baseline:false,intent:"",setting:"public"}]})}>Label dialogue</button>
    </div>}
    {turns.map((t,i)=><div className={card+" "+group} key={i}>
      <span>Ch {data.chapters.find(c=>c.id===t.chapter)?.number??"removed"}</span>
      <label>Paragraph <input type="number" min={1} value={t.paragraph} className={field+" w-20"} onChange={e=>turn(i,{paragraph:+e.target.value})}/></label>
      {(["speaker","listener","era","intent"] as const).map(k=><input key={k} className={field+" w-36"} aria-label={k} placeholder={k==="intent"?"Intent (optional)":k} value={t[k]} onChange={e=>turn(i,{[k]:e.target.value})}/>)}
      <select aria-label="Setting" className={field} value={t.setting} onChange={e=>turn(i,{setting:e.target.value})}>{options(["public","private","thought"])}</select>
      <label><input type="checkbox" checked={t.baseline} onChange={e=>turn(i,{baseline:e.target.checked})}/> Baseline</label>
      <button className={btn} onClick={()=>turn(i)}>Remove label</button>
    </div>)}
    {!!turns.length && <p>Use one paragraph per speaker. Intent marks deliberate variations. Thoughts are measured separately from speech.</p>}
    <div className={group}>
      <button className={btn} disabled={!draft} onClick={()=>void submit("save")}>Save review controls</button>
      {draft && <button className={btn} onClick={()=>{setDraft(undefined);void refresh();}}>Discard changes</button>}
      <button className={btn} disabled={!!draft} onClick={()=>void submit("manual")}>Review manuscript</button>
      {ch && ["scene","chapter"].map(t=><button key={t} className={btn} disabled={!!draft} onClick={()=>void submit(t)}>Review completed {t}</button>)}
    </div>
    {error && <p role="alert">{error}</p>}
    {local && local.serial===data.serial && (!local.report.fingerprint||local.report.fingerprint===data.fingerprint) && <Results id={id} report={local.report}/>}
    {data.stale && <p>Saved inputs changed. Run review again.</p>}
    {data.report && <><h3 className="font-semibold">Saved manuscript report</h3><Results id={id} report={data.report}/></>}
    {ch && <Blind key={ch.id} id={id} chapter={ch.id} data={data} refresh={refresh}/>}
  </fieldset>;
}

export function ReviewControls({id}:{id:string}){
  const ready = useHydrated();
  const [open,setOpen]=useState(false);
  const q=useQuery({queryKey:["review-book",id],queryFn:()=>api.get<Book>(root(id)),gcTime:0,enabled:open});
  return <section className={card+" mt-5"}>
    <button className="font-semibold text-gall disabled:opacity-50" disabled={!ready}
      aria-expanded={open} onClick={()=>setOpen(!open)}>
      {ready ? "Manuscript review" : "Loading manuscript review…"}
    </button>
    {open && (q.error?<p role="alert">{friendlyError(q.error)}</p>:q.data?<Controls id={id} data={q.data} refresh={async()=>{await q.refetch({throwOnError:true});}}/>:<p>Loading review controls…</p>)}
  </section>;
}
