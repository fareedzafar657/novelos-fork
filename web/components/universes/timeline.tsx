"use client";

import { useEffect, useState } from "react";
import { Page, PageHeader } from "@/components/ui/page";
import { api } from "@/lib/api";
import { friendlyError } from "@/lib/errors";
import example from "./timeline-example.json";

const fields = {
  events: "kind order earliest latest actor birth place requires alternatives needed about chapter scene",
  places: "kind aliases territory since until",
  routes: "origin destination via since until minimum maximum distance slow fast rest gate_after gate_latest closes reopens",
  journeys: "departure route birth registration exam lesson attendance courier exception",
  skills: "training access inheritance equipment resource cost recovery counters",
  uses: "event skill training completed interrupted access inheritance equipment available previous restored counter exception",
};
type Section = keyof typeof fields;
type Waiver = { scope: string; reason: string; evidence: string };
type Entry = { id: string; label: string; evidence: string; exception?: Waiver | null;
  [name: string]: string | number | boolean | string[] | Waiver | null | undefined };
type World = Record<Section, Entry[]>;
type Check = { status: string; reason: string; evidence: string[]; guaranteed?: boolean; margin?: number[]; original?: Check };
type Result = Check & { id: string; window?: string[]; ages?: number[]; arrival?: string[]; delivery_window?: string[];
  remaining?: number; checks: Record<string, Check> };
type View = {
  world: World; revision: number; variants: string[]; variant: string; matches: Entry[];
  chapters: { id: string; title: string; revision: number; number: number; blocks: string[] }[];
  report: { chronological: Result[]; narrative: string[]; journeys: Result[]; uses: Result[] };
};
const sections = Object.keys(fields) as Section[];
const links: Record<string, Section> = { attendance: "events", birth: "events", place: "places", territory: "places", origin: "places", destination: "places",
  route: "routes", departure: "events", exam: "events", lesson: "events", registration: "events", event: "events",
  skill: "skills", previous: "uses", training: "events", about: "events" };
const numeric = "order needed minimum maximum distance slow fast rest gate_after gate_latest courier cost recovery completed available restored".split(" ");
const times = "earliest latest since until closes reopens".split(" ");
const many = "requires alternatives aliases via counters".split(" ");
const names: Record<string, string> = { id: "Stable ID", label: "Name", order: "Narrative order", since: "From",
  until: "Until (exclusive)", gate_after: "Earliest gate (min)", gate_latest: "Latest gate (min)", minimum: "Min minutes", maximum: "Max minutes",
  slow: "Min speed / hour", fast: "Max speed / hour", courier: "Courier minutes", requires: "Prerequisite IDs", alternatives: "Alternative event IDs", needed: "Minimum alternatives", attendance: "Training requiring this lesson",
  via: "Landmark IDs", evidence: "Evidence or source locator", completed: "Completed minutes", rest: "Rest minutes",
  recovery: "Recovery minutes", previous: "Prior use", counter: "Counter or none", about: "Related event" };
const field = "rounded-md border border-rule bg-paper px-2 py-1.5 text-sm text-ink";
const btn = field + " font-semibold hover:bg-wash disabled:opacity-50";
const primary = "rounded-md bg-gall px-3 py-2 text-sm font-semibold text-paper disabled:opacity-50";
const format = (range?: string[]) => range?.length ? [...new Set(range)].join(" – ").replaceAll("T", " ") : "Time unknown";
const colors: Record<string, string> = { possible: "text-gall", impossible: "text-red-600", uncertain: "text-amber-700" };

function Verdict({ check }: { check: Check }) {
  return <div className="text-sm">
    <strong className={colors[check.status]}>{check.status}{check.guaranteed ? " · throughout" : ""}</strong> · {check.reason}
    <p className="text-xs text-muted">{check.evidence.join(" · ")}</p>
    {check.margin && <p className="text-xs">Deadline margin {check.margin.join(" to ")} min</p>}
    {check.original && <p>Before exception · {check.original.status} · {check.original.reason}</p>}
  </div>;
}

function Results({ view }: { view: View }) {
  const [narrative, setNarrative] = useState(false);
  const { report, world } = view;
  const events = [...report.chronological];
  if (narrative) events.sort((a, b) => report.narrative.indexOf(a.id) - report.narrative.indexOf(b.id));
  return <section className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="font-display text-2xl">Story time</h2>
      <button className={btn} onClick={() => setNarrative(!narrative)}>{narrative ? "Show chronological order" : "Show narrative order"}</button>
    </div>
    {!events.length && <p className="text-sm text-body">Add a dated event or open the practice itinerary to explore the checks.</p>}
    {([["journeys", report.journeys], ["uses", report.uses], ["events", events]] as const).map(([section, rows]) =>
      <div key={section} className="space-y-3">{rows.map(row => {
        const item = world[section].find(e => e.id === row.id)!;
        return <article key={row.id} className="rounded-xl border border-rule bg-paper p-4">
          <p className="label">{String(item.kind ?? section)} · {row.id}</p>
          <h3 className="mb-1 font-semibold text-ink">{item.label}</h3>
          {section !== "uses" && <p className="mb-1 text-sm tabular-nums">{format(row.arrival ?? row.window)}</p>}
          {!!row.ages?.length && <p className="text-sm">Age {[...new Set(row.ages)].join("–")}</p>}
          {!!row.delivery_window?.length && <p className="text-sm">Potential delivery · {format(row.delivery_window)}</p>}
          {row.remaining != null && <p>Remaining · {row.remaining}</p>}
          <Verdict check={row} />
          {Object.entries(row.checks).map(([name, check]) => <div key={name} className="mt-2 border-t border-rule pt-2">
            <p className="text-sm font-semibold capitalize">{section === "events" ? "Dependency" : name}</p>
            <Verdict check={check} />
          </div>)}
        </article>;
      })}</div>)}
  </section>;
}

function EntryForm({ row, section, world, view, update }: {
  row: Entry; section: Section; world: World; view: View; update: (patch: Partial<Entry>) => void;
}) {
  return <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
    {("id label evidence " + fields[section]).split(" ").map(key => {
      const value = row[key];
      const input = field + " block w-full";
      const chapter = view.chapters.find(c => c.id === row.chapter);
      if (key === "chapter") return <div key={key}><label>Chapter anchor
        <select className={input} value={String(row.chapter ?? "")} onChange={e => {
          const next = view.chapters.find(c => c.id === e.target.value);
          update({ chapter: next?.id, revision: next?.revision, scene: null });
        }}><option value="">Unlinked</option>
          {view.chapters.map(c => <option key={c.id} value={c.id}>{c.number} · {c.title}</option>)}
        </select></label>
        {chapter && chapter.revision !== row.revision && <button className={btn} onClick={() => update({ revision: chapter.revision, scene: null })}>Link latest revision</button>}
      </div>;
      if (key === "exception") {
        const waiver = row.exception;
        return <div key={key} className="space-y-2 sm:col-span-2">
          <label>Intentional exception
            <select className={input} value={waiver?.scope ?? ""} onChange={e => update({ exception: e.target.value ?
              { scope: e.target.value, reason: "", evidence: "" } : null })}>
              <option value="">None</option>
              {(section === "journeys" ? ["registration"] : ["training", "access", "inheritance", "equipment", "resource", "recovery", "counter"]).map(s => <option key={s}>{s}</option>)}
            </select>
          </label>
          {waiver && (["reason", "evidence"] as const).map(k => <input key={k} className={input} placeholder={k}
            aria-label={`Exception ${k}`} value={waiver[k]} onChange={e => update({ exception: { ...waiver, [k]: e.target.value } })} />)}
        </div>;
      }
      const bool = section === "uses" && ["access", "inheritance", "equipment", "interrupted"].includes(key);
      const num = numeric.includes(key) || (section === "skills" && key === "training");
      const link = !num && links[key];
      const options = key === "kind" ? (section === "places" ? ["territory", "settlement", "landmark"] :
        "event birth departure arrival registration lesson deadline testimony delivery read use training interruption".split(" ")) :
        key === "scene" ? chapter?.blocks ?? [] : bool ? ["true", "false"] : link ? world[link].map(e => e.id) : undefined;
      const title = section === "skills" && key === "training" ? "Training minutes" : names[key] ?? key;
      return <label key={key} className={"min-w-0 first-letter:uppercase " + (key === "evidence" ? "sm:col-span-2" : "")}>{title}
        {options ? <select className={input} value={String(value ?? "")} onChange={e => {
          const v = e.target.value;
          update({ [key]: v ? bool ? v === "true" : v : null });
        }}>
          {key !== "kind" && key !== "interrupted" && <option value="">Unknown</option>}
          {value && !options.includes(String(value)) && <option value={String(value)}>Missing · {String(value)}</option>}
          {options.map(v => <option key={v} value={v}>{link ? `${v} · ${world[link].find(e => e.id === v)?.label}` : v}</option>)}
        </select> : <input className={input} value={Array.isArray(value) ? value.join(",") : String(value ?? "")}
          type={num ? "number" : "text"} min={num ? 0 : undefined}
          placeholder={times.includes(key) ? "0012-10-07T08:00" : many.includes(key) ? "Comma separated" : ""}
          onChange={e => {
            const v = e.target.value;
            update({ [key]: many.includes(key) ? v ? v.split(",") : [] : num ? v === "" ? undefined : Number(v) : v || undefined });
          }} />}
      </label>;
    })}
  </div>;
}

export default function Timeline({ id }: { id: string }) {
  const url = `/projects/${id}/timeline`;
  const [view, setView] = useState<View>();
  const [world, setWorld] = useState<World>();
  const [section, setSection] = useState<Section>("events");
  const [dirty, setDirty] = useState(false);
  const [outdated, setOutdated] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [query, setQuery] = useState("");
  const [at, setAt] = useState("");
  useEffect(() => {
    let active = true;
    api.get<View>(url).then(data => {
      if (active) { setView(data); setWorld(data.world); }
    }).catch(error => { if (active) setMessage(friendlyError(error)); });
    return () => { active = false; };
  }, [url]);

  function edit(next: World) {
    setWorld(next);
    setDirty(true);
    setOutdated(true);
    setMessage("Changes pending. Preview to recalculate.");
  }
  async function run(action: "load" | "preview" | "save" | "copy", variant = view?.variant) {
    if (!view || !world || busy) return;
    if (action === "load" && dirty && !window.confirm("Discard unsaved timeline changes?")) return;
    setBusy(true);
    try {
      const next = action === "load" ? await api.get<View>(`${url}?variant=${variant}`) :
        await api.post<View>(url + (action === "preview" ? "/preview" : ""), {
          variant: action === "copy" ? name : view.variant, revision: action === "copy" ? 0 : view.revision,
          world, query, at: at || null,
        });
      setOutdated(false);
      setView(next);
      setWorld(next.world);
      setDirty(action === "preview" && dirty);
      if (action === "load") { setQuery(""); setAt(""); }
      if (action === "copy") setName("");
      setMessage(action === "preview" ? "Preview only. Saved timeline unchanged." : action === "load" ? "" : "Timeline saved.");
    } catch (err) { setMessage(friendlyError(err)); }
    finally { setBusy(false); }
  }
  if (!world || !view) return <Page><p role="status">{message || "Loading timeline…"}</p></Page>;
  return <Page wide>
    <PageHeader eyebrow="Story" title="Timeline" description="Compare story order with elapsed time. Check travel, prerequisites and abilities against your evidence." />
    <fieldset disabled={busy} className="min-w-0 space-y-5">
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-rule bg-sheet p-3">
        <select aria-label="Timeline variant" className={field} value={view.variant} onChange={e => void run("load", e.target.value)}>
          {view.variants.map(v => <option key={v}>{v}</option>)}
        </select>
        <span className="text-sm">Revision {view.revision}{dirty ? " · Unsaved" : ""}</span>
        <button className={btn} onClick={() => void run("load")}>Reload</button>
        <button className={btn} onClick={() => void run("preview")}>Preview</button>
        <button className={primary} disabled={!dirty && view.revision > 0} onClick={() => void run("save")}>Save timeline</button>
        <input className={field + " w-36"} placeholder="Alternative ID" aria-label="Alternative ID" value={name} onChange={e => setName(e.target.value)} />
        <button className={btn} disabled={!name || view.variants.includes(name)} onClick={() => void run("copy")}>Save as alternative</button>
      </div>
      {message && <p role="status" className="text-sm font-semibold">{message}</p>}
      <div className="grid gap-8 lg:grid-cols-2">
        <div className="min-w-0 space-y-4">
          <div className="flex flex-wrap gap-1">{sections.map(key => <button key={key} aria-pressed={section === key}
            className={`${section === key ? primary : btn} capitalize`} onClick={() => setSection(key)}>{key}</button>)}</div>
          <p className="text-sm text-body">Use local time in YYYY-MM-DDTHH:mm format. Leave unknown times blank. Durations are in minutes. Keep IDs stable when editing linked records.</p>
          {!world.events.length && sections.every(k => !world[k].length) &&
            <button className={btn} onClick={() => edit(example)}>Try a practice itinerary</button>}
          {world[section].map((row, i) => <details key={section + i} className="rounded-xl border border-rule bg-sheet p-3 text-sm">
            <summary className="cursor-pointer font-semibold">{row.label || row.id} · {row.id}</summary>
            <div className="mt-3 space-y-3">
              <EntryForm row={row} section={section} world={world} view={view} update={patch =>
                edit({ ...world, [section]: world[section].map((r, j) => i === j ? { ...r, ...patch } : r) })} />
              <button className={btn} onClick={() => edit({ ...world, [section]: world[section].filter((_, j) => j !== i) })}>Remove record</button>
            </div>
          </details>)}
          <button className={btn} onClick={() => edit({ ...world, [section]: [...world[section], {
            id: section + Date.now(), label: "", evidence: "", ...(section === "events" ? { kind: "event", order: world.events.length + 1 } :
              section === "places" ? { kind: "settlement" } : section === "uses" ? { interrupted: false } : {}),
          }] })}>Add record</button>
          <h2 className="font-display text-xl">Historical geography</h2>
          <div className="flex flex-wrap gap-2">
            <input className={field} placeholder="Place, alias or route" aria-label="Geography search" value={query} onChange={e => setQuery(e.target.value)} />
            <input className={field} placeholder="As of YYYY-MM-DDTHH:mm" aria-label="As of" value={at} onChange={e => setAt(e.target.value)} />
            <button className={btn} onClick={() => void run("preview")}>Search</button>
          </div>
          {!outdated && view.matches.map(m => <p className="text-sm" key={String(m.kind) + m.id}><strong>{m.label}</strong> · {String(m.kind)} · {m.evidence}
            {m.kind === "route" && ` · ${m.origin} → ${m.destination}`}
            {!!m.territory && ` · ${m.territory}`}
            {(m.since || m.until) && ` · ${m.since || "?"} to ${m.until || "?"}`}</p>)}
          {!outdated && !view.matches.length && <p className="text-sm text-muted">No matching records.</p>}
        </div>
        {outdated ? <p className="text-sm text-body">Preview to check the edited records.</p> : <Results view={view} />}
      </div>
    </fieldset>
  </Page>;
}
