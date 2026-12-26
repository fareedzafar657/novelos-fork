"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { fieldsFor, structures, type Draft, type Entry, type Mapping, type Report, type Result, type Structure } from "@/lib/api/structure";
import type { Detail, Release } from "@/lib/api/universes";
import { card, Categories, Choice, Records } from "./schema-fields";

type Props = { release: Detail; releases: Release[]; saved: (release: Detail) => Promise<void> };

export function SchemaEditor(props: Props) {
  const [open, setOpen] = useState(false);
  const id = props.release.id;
  const data = useQuery({ queryKey: ["structure", id], queryFn: () => structures.inspect(id), enabled: open });
  return <details className="space-y-4 rounded-xl border border-rule bg-sheet p-5"
    onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-display text-xl font-semibold text-ink">Structure and records</summary>
    {data.isPending && <p>Loading structure...</p>}
    {data.error && <p role="alert">{data.error.message}</p>}
    {data.data && <Workspace {...props} initial={data.data.draft} results={data.data.results} />}
  </details>;
}

function Workspace({ release, releases, saved, initial, results }: Props & { initial: Draft; results: Result[] }) {
  const [draft, setDraft] = useState(initial);
  const [rollback, setRollback] = useState("");
  const [tab, setTab] = useState("Categories");
  const latest = !releases.some(r => r.number > release.number);
  const body = rollback ? { rollback_to: rollback } : { draft };
  const review = useMutation({ mutationFn: () => structures.preview(release.id, body) });
  const publish = useMutation({ mutationFn: (token: string) => structures.publish(release.id, body, token), onSuccess: saved });
  function reset() {
    review.reset();
    publish.reset();
  }
  function change(next: Draft) {
    reset();
    setDraft(next);
  }
  const report = review.data;
  const add = (mapping: Mapping) => change({ ...draft, mappings: [...draft.mappings.filter(
    m => m.record !== mapping.record || m.target !== mapping.target), mapping] });
  return <>
    <p>Release v{release.number} / {initial.structure.categories.length} categories / {initial.records.length} records</p>
    {!latest && <p>This release is read-only. To restore it, open the latest release and choose this version under rollback.</p>}
    <fieldset className="space-y-4" disabled={review.isPending || publish.isPending}>
      <div className="flex flex-wrap gap-2">
        {["Categories", "Records", "Values", ...(latest ? ["Mappings", "Rollback"] : [])].map(label =>
          <Button key={label} size="sm" aria-pressed={tab === label} variant={tab === label ? "primary" : "secondary"}
            onClick={() => { setTab(label); if (rollback) { setRollback(""); reset(); } }}>{label}</Button>)}
      </div>
      {tab === "Values" && <Values results={results} shape={initial.structure} records={initial.records} />}
      {tab === "Rollback" && <div className={card}>
        <p>Restore an earlier structure and its records as a new release. This replaces any unsaved edits on publication. Book pins stay unchanged.</p>
        <Choice label="Earlier release" value={rollback} items={releases.filter(r => r.id !== release.id)
          .map(r => ({ key: r.id, name: r.name + " v" + r.number }))}
          set={id => { setRollback(id); reset(); }} />
      </div>}
      {tab === "Mappings" && <Mappings id={release.id} initial={initial} draft={draft} add={add} />}
      {(tab === "Categories" || tab === "Records") && <fieldset disabled={!latest}>
        {tab === "Categories" ? <Categories shape={draft.structure} change={structure => change({ ...draft, structure })} /> :
          <Records shape={draft.structure} records={draft.records} originals={initial.records}
            change={records => change({ ...draft, records })} />}
      </fieldset>}
      {!rollback && draft.mappings.map((m, i) => <div key={i} className={card}>
        <p>{describe(m, initial, draft)}</p>
        <Button size="sm" variant="ghost" onClick={() => change({ ...draft, mappings: draft.mappings.filter(x => x !== m) })}>Remove mapping</Button>
      </div>)}
      {latest && <Button variant="secondary" disabled={tab === "Rollback" && !rollback}
        onClick={() => { publish.reset(); review.mutate(); }}>{rollback ? "Preview rollback" : "Preview structure"}</Button>}
      {review.error && <p role="alert" className="text-fail">{review.error.message}</p>}
      {report && <div className={card}>
        <Impact initial={initial} report={report} />
        {!rollback && report.suggestions.map(({ mapping, evidence, value }, i) => <div className={card} key={i}>
          <p>{describe(mapping, initial, draft)} / {String(value)}</p>
          <p>Evidence supplied / {evidence}</p>
          <Button variant="secondary" size="sm" onClick={() => add(mapping)}>Use this mapping</Button>
        </div>)}
        {report.truncated && !rollback && <p>Suggestion limit reached. Use Mappings to review further choices manually.</p>}
        <p>Only selected mappings will be applied. Missing values stay unknown. Previous releases remain available.</p>
        <div className="flex flex-wrap gap-2">
          <Button disabled={publish.isError} onClick={() => publish.mutate(report.confirmation)}>
            {rollback ? "Confirm rollback" : "Publish new release"}
          </Button>
          <Button variant="ghost" onClick={reset}>Cancel preview</Button>
        </div>
        {publish.error && <p role="alert" className="text-fail">{publish.error.message}</p>}
      </div>}
    </fieldset>
  </>;
}

function describe(m: Mapping, initial: Draft, draft: Draft) {
  const old = initial.records.find(r => r.key === m.record);
  const next = draft.records.find(r => r.key === m.record);
  const source = fieldsFor(initial.structure, old?.category ?? "").find(f => f.key === m.source);
  const target = fieldsFor(draft.structure, next?.category ?? "").find(f => f.key === m.target);
  return (old?.name ?? m.record) + " / " + (source?.name ?? m.source) + " to " + (target?.name ?? m.target);
}

function Mappings({ id, initial, draft, add }: {
  id: string; initial: Draft; draft: Draft; add: (m: Mapping) => void;
}) {
  const [record, setRecord] = useState("");
  const [source, setSource] = useState("");
  const [target, setTarget] = useState("");
  const [agent, setAgent] = useState("");
  const old = initial.records.find(r => r.key === record);
  const next = draft.records.find(r => r.key === record);
  const sources = fieldsFor(initial.structure, old?.category ?? "").filter(f => old?.values[f.key] !== undefined);
  const targets = fieldsFor(draft.structure, next?.category ?? "").filter(f =>
    !f.formula && next?.values[f.key] === undefined && f.kind === sources.find(x => x.key === source)?.kind);
  const agents = useQuery({ queryKey: ["structure-agents", id], queryFn: () => structures.agents(id) });
  const chosen = agents.data?.find(a => a.id === agent);
  const ai = useMutation({ mutationFn: () => structures.suggest(id, chosen!, draft.structure) });
  return <div className={card}>
    <p>Copy selected values and their evidence from this release to empty fields of the same type. Preview before publishing.</p>
    <Choice label="Source record" items={initial.records} value={record} set={v => { setRecord(v); setSource(""); setTarget(""); }} />
    <Choice label="From field" items={sources} value={source} set={v => { setSource(v); setTarget(""); }} />
    {old && source && <p>{String(old.values[source])} / {old.evidence[source] || "No evidence supplied"}</p>}
    <Choice label="To field" items={targets} value={target} set={setTarget} />
    <Button size="sm" variant="secondary" disabled={!target} onClick={() => add({ record, source, target })}>Select mapping</Button>
    <details className="space-y-3">
      <summary className="cursor-pointer font-semibold">Optional AI suggestions</summary>
      <p>This sends old and proposed field IDs, labels and types to the selected agent&apos;s model. Record values, evidence and manuscript text stay local. Provider permissions and spending limits apply.</p>
      <Choice label="Agent on a linked book" empty="Choose an eligible agent" value={agent} set={setAgent}
        items={(agents.data ?? []).map(a => ({ key: a.id, name: a.book + " / " + a.name }))} />
      <Button size="sm" variant="secondary" disabled={!chosen || ai.isPending} onClick={() => ai.mutate()}>Send field labels for suggestions</Button>
      {(agents.error || ai.error) && <p role="alert">{(agents.error ?? ai.error)?.message}</p>}
      {ai.data?.length === 0 && <p>No compatible suggestions.</p>}
      {ai.data?.map((m, i) => <div key={i}><p>{describe(m, initial, draft)}</p>
        <Button size="sm" variant="secondary" onClick={() => add(m)}>Select suggestion</Button></div>)}
    </details>
  </div>;
}

function Impact({ report, initial }: { report: Report; initial: Draft }) {
  const category = (k: string) => [...report.structure.categories, ...initial.structure.categories].find(t => t.key === k)?.name ?? k;
  const record = (k: string) => [...report.records, ...initial.records].find(r => r.key === k)?.name ?? k;
  return <>
    <h3 className="font-semibold text-ink">Compatibility review</h3>
    <p>Changed categories / {report.changed_categories.map(category).join(", ") || "None"}</p>
    {report.structure.categories.map(c => {
      const previous = initial.structure.categories.find(t => t.key === c.key);
      return c.fields.map(f => {
        const old = previous?.fields.find(a => a.key === f.key);
        if (!old || (old.name === f.name && old.kind === f.kind)) return null;
        return <p key={c.key + "/" + f.key}>{c.name} / {old.name} ({old.kind}) &rarr; {f.name} ({f.kind})</p>;
      });
    })}
    <p>Affected records / {report.affected.map(record).join(", ") || "None"}</p>
    <p>Books keeping their pins / {report.pins.map(p => p.title + " v" + p.number).join(", ") || "None"}</p>
    {report.archived.length > 0 && <p>Only in previous releases / {report.archived.map(record).join(", ")}</p>}
    {report.records.map(row => {
      const prior = initial.records.find(r => r.key === row.key);
      if (!prior) return null;
      return <div key={row.key}>
        {prior.category !== row.category && <p>{row.name} / {category(prior.category)} &rarr; {category(row.category)}</p>}
        {Object.entries(row.values).map(([key, value]) => {
          if (prior.values[key] === undefined || prior.values[key] === value) return null;
          const attr = fieldsFor(report.structure, row.category).find(f => f.key === key);
          return <p key={key}>{row.name} / {attr?.name} changed from {String(prior.values[key])} to {String(value)}</p>;
        })}
      </div>;
    })}
    {report.removed.map((r, i) => {
      const old = initial.records.find(row => row.key === r.record);
      const f = fieldsFor(initial.structure, old?.category ?? "").find(a => a.key === r.field);
      return <p key={i}>Value leaving this release / {record(r.record)} / {f?.name} / {String(r.value)}</p>;
    })}
    {Object.entries(report.dependencies).map(([k, defs]) => {
      const name = (id: string) => fieldsFor(report.structure, k).find(f => f.key === id)?.name;
      return defs.map(f => <p key={k + "/" + f.key}>{category(k)} / {f.name}
        {f.target && " links to " + category(f.target)}
        {f.formula && " = " + name(f.formula.left) + " " + f.formula.op + " " + name(f.formula.right)}
        {f.when && " when " + name(f.when.field) + " = " + String(f.when.equals)}</p>);
    })}
    <Values results={report.results} shape={report.structure} records={report.records} />
  </>;
}

function Values({ shape, results, records }: { shape: Structure; results: Result[]; records?: Entry[] }) {
  if (!results.length) return <p>No records in this release.</p>;
  return <div className="space-y-2 break-words">{results.map(r => {
    const row = records?.find(entry => entry.key === r.key);
    const fields = row ? fieldsFor(shape, row.category) : shape.categories.flatMap(t => t.fields);
    const label = (k: string) => fields.find(f => f.key === k)?.name ?? k;
    return <div className={card} key={r.key}>
      <strong>{r.name}</strong>
      {Object.entries(r.active).map(([key, value]) => <p key={key}>{label(key)} / {
        fields.find(f => f.key === key)?.kind === "reference" ? records?.find(e => e.key === value)?.name ?? String(value) : String(value)
      }</p>)}
      {r.pending.length > 0 && <p>Pending / {r.pending.map(label).join(", ")}</p>}
      {r.inactive.length > 0 && <p>Inactive / {r.inactive.map(label).join(", ")}</p>}
    </div>;
  })}</div>;
}
