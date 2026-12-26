"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, Input, Textarea, inputClass } from "@/components/ui/field";
import { ruleApi, type Evaluation, type Predicate, type Review, type Rule } from "@/lib/api/rules";
import { fieldsFor, structures, type Attribute, type Entry, type State } from "@/lib/api/structure";
import type { Detail } from "@/lib/api/universes";
import { card, Choice, grid, newKey, ValueInput } from "./schema-fields";

type Props = { id: string; latest: boolean; saved: (row: Detail) => Promise<void> };
const blank = (): Predicate => ({ field: "", op: "eq", value: "" });
const operators = { eq: "equals", ne: "differs from", gt: "above", ge: "at least", lt: "below", le: "at most" };
const groups = { when: "When all match", alternatives: "Alternatives", exceptions: "Exceptions" };

function Tests({ group, fields, entries, tests, update }: {
  group: keyof typeof groups; fields: Attribute[]; entries: Entry[]; tests: Predicate[]; update: (tests: Predicate[]) => void;
}) {
  const exception = group === "exceptions";
  const label = exception ? "exception" : group === "when" ? "trigger" : "alternative";
  return <div className={card}>
    <h4 className="font-semibold">{groups[group]}</h4>
    {!tests.length && <p>{group === "when" ? "Always applies in this category." : exception ? "No exceptions." : "Add at least one alternative."}</p>}
    {tests.map((t, i) => {
      const field = fields.find(f => f.key === t.field);
      const patch = (data: Partial<Predicate>) => update(tests.map((item, j) => j === i ? { ...item, ...data } : item));
      return <div key={i} className="space-y-2 border-t border-rule pt-2">
        <div className={grid}>
          <Choice label={"Field for " + label + " " + (i + 1)} items={fields} value={t.field}
            set={key => patch({ field: key, op: "eq", value: "" })} />
          <Field label="Comparison"><select className={inputClass} value={t.op}
            onChange={e => patch({ op: e.target.value as Predicate["op"] })}>
            {Object.entries(operators).filter(([op]) => field?.kind === "number" || ["eq", "ne"].includes(op))
              .map(([op, name]) => <option key={op} value={op}>{name}</option>)}
          </select></Field>
        </div>
        {field && <ValueInput attr={field} entries={entries} label={"Value for " + label + " " + (i + 1)}
          value={t.value} set={v => patch({ value: v ?? "" })} />}
        {exception && <Field label="Exception reason"><Input maxLength={1000} value={t.reason ?? ""}
          onChange={e => patch({ reason: e.target.value })} /></Field>}
        <Button variant="ghost" size="sm" onClick={() => update(tests.filter((_, j) => i !== j))}>Remove {label}</Button>
      </div>;
    })}
    <Button variant="secondary" size="sm" disabled={tests.length >= 8}
      onClick={() => update([...tests, blank()])}>Add {label}</Button>
  </div>;
}

function EditRule({ rule, data, update, remove }: {
  rule: Rule; data: State; update: (r: Rule) => void; remove: () => void;
}) {
  const shape = data.draft.structure;
  const fields = fieldsFor(shape, rule.category);
  return <div className="space-y-3">
    <Field label="Rule title"><Input maxLength={120} value={rule.title}
      onChange={e => update({ ...rule, title: e.target.value })} /></Field>
    <Field label="Description"><Textarea maxLength={1000} value={rule.description}
      onChange={e => update({ ...rule, description: e.target.value })} /></Field>
    <Choice label="Category and its subtypes" items={shape.categories} value={rule.category}
      set={category => update({ ...rule, category })} />
    <div className={grid}>
      <Field label="Rule strength"><select className={inputClass} value={rule.kind}
        onChange={e => update({ ...rule, kind: e.target.value as Rule["kind"] })}>
        <option value="strict">Strict requirement</option><option value="tendency">Tendency</option>
        <option value="speculation">Speculation</option>
      </select></Field>
      <Field label="Maximum severity"><select className={inputClass} value={rule.severity}
        onChange={e => update({ ...rule, severity: e.target.value as Rule["severity"] })}>
        <option value="error">Error</option><option value="warning">Warning</option><option value="info">Information</option>
      </select></Field>
    </div>
    {rule.kind !== "strict" && <p>{rule.kind === "tendency" ? "Tendencies can warn but never cause a violation." :
      "Speculation is informational only."}</p>}
    <Tests group="when" fields={fields} entries={data.draft.records} tests={rule.when} update={when => update({ ...rule, when })} />
    <Field label="Action"><select className={inputClass} value={rule.action}
      onChange={e => update({ ...rule, action: e.target.value as Rule["action"] })}>
      <option value="require">Require at least one match</option><option value="forbid">Forbid any match</option>
    </select></Field>
    <Tests group="alternatives" fields={fields} entries={data.draft.records} tests={rule.alternatives}
      update={alternatives => update({ ...rule, alternatives })} />
    <Tests group="exceptions" fields={fields} entries={data.draft.records} tests={rule.exceptions}
      update={exceptions => update({ ...rule, exceptions })} />
    <Button variant="ghost" size="sm" onClick={remove}>Remove rule from draft</Button>
  </div>;
}

function Results({ rules, report }: { rules: Rule[]; report: Evaluation }) {
  const [limit, setLimit] = useState(25);
  const title = (key: string) => rules.find(r => r.key === key)?.title;
  return <div className="space-y-2 break-words">
    {report.conflicts.map(pair => <p role="alert" className="font-semibold" key={pair.left + "/" + pair.right}>
      {pair.blocking ? "Resolve before publication" : "Advisory conflict"} / {title(pair.left)} and {title(pair.right)}
    </p>)}
    <p>{report.decisions.length} decisions across matching categories</p>
    {report.decisions.slice(0, limit).map(d => <div key={d.rule + "/" + d.record} className={card}>
      <strong>{title(d.rule)} / {d.name}</strong>
      <p className={d.severity === "error" ? "font-semibold text-fail" : "text-ink"}>{d.status} / {d.severity}</p>
      <p>{d.reason} {d.missing.join(", ")}</p>
    </div>)}
    {report.decisions.length > limit &&
      <Button size="sm" variant="secondary" onClick={() => setLimit(limit + 25)}>Show more decisions</Button>}
  </div>;
}

export function PinnedReview({ project, number }: { project: string; number: number }) {
  const check = useMutation({ mutationFn: () => ruleApi.pinned(project) });
  return <div className="space-y-2">
    <Button size="sm" variant="secondary" disabled={check.isPending} onClick={() => check.mutate()}>Check records against v{number} rules</Button>
    {check.error && <p role="alert">{check.error.message}</p>}
    {check.data && <Results rules={check.data.rules} report={check.data} />}
  </div>;
}

function NaturalLanguage({ id, add }: { id: string; add: (rule: Rule) => void }) {
  const [text, set] = useState("");
  const [agent, choose] = useState("");
  const agents = useQuery({ queryKey: ["structure-agents", id], queryFn: () => structures.agents(id) });
  const selected = agents.data?.find(a => a.id === agent);
  const ai = useMutation({ mutationFn: () => ruleApi.suggest(id, selected!, text), onSuccess: rule => { add(rule); set(""); } });
  return <details className={card}>
    <summary className="cursor-pointer font-semibold">Propose a rule with AI</summary>
    <p>Send this description, category names, field labels, identifiers and types to the selected agent&apos;s model. Provider permissions and spending limits apply. The result opens as an editable draft.</p>
    <Choice label="Agent from a book on this release" items={(agents.data ?? []).map(a =>
      ({ key: a.id, name: a.book + " / " + a.name }))} value={agent} set={choose} />
    {agents.data?.length === 0 && <p>No eligible agents. Check book membership and access settings.</p>}
    <Field label="Describe the rule"><Textarea maxLength={1000} value={text} onChange={e => set(e.target.value)} /></Field>
    <Button size="sm" variant="secondary" disabled={!selected || !text.trim() || ai.isPending} onClick={() => ai.mutate()}>
      Request proposal
    </Button>
    {(ai.error || agents.error) && <p role="alert">{(ai.error ?? agents.error)?.message}</p>}
  </details>;
}

function Editor({ id, latest, saved, data, initial }: Props & { data: State; initial: Review }) {
  const [rules, setRules] = useState(initial.rules);
  const [focus, select] = useState(rules[0]?.key ?? "");
  const [scenario, setScenario] = useState<Entry | null>(null);
  const [scenarioKey] = useState(newKey);
  const shape = data.draft.structure;
  const rule = rules.find(r => r.key === focus);
  const body = { rules, scenario };
  const test = useMutation({ mutationFn: async () => latest ? ruleApi.preview(id, body) : ruleApi.review(id, scenario) });
  const publish = useMutation({ mutationFn: (token: string) => ruleApi.publish(id, body, token), onSuccess: saved });
  function reset() { test.reset(); publish.reset(); }
  function change(next: Rule[]) { reset(); setRules(next); }
  function add(next: Rule) { change([...rules, next]); select(next.key); }
  const result = test.data;
  if (!shape.categories.length) return <p>Publish a category and its fields in Structure and records first.</p>;
  return <fieldset className="space-y-4" disabled={test.isPending || publish.isPending}>
    <p>Rules check structured records in this release. Unknown inputs stay unresolved. Books keep their current release.</p>
    {!latest && <p>This release is read-only. You can still test a scenario.</p>}
    <Choice label="Rule in this release" items={rules.map(r => ({ key: r.key, name: r.title || "Untitled rule" }))}
      value={focus} set={select} empty={rules.length ? "Choose a rule" : "No rules yet"} />
    {latest && rules.length < 64 && <>
      <Button variant="secondary" size="sm" onClick={() => add({
        key: newKey(), title: "", description: "", kind: "strict", severity: "error", category: shape.categories[0].key,
        when: [], action: "require", alternatives: [blank()], exceptions: [],
      })}>Add rule</Button>
      <NaturalLanguage id={id} add={add} />
    </>}
    {rule && <fieldset disabled={!latest}>
      <EditRule data={data} rule={rule} update={next => change(rules.map(r => r === rule ? next : r))}
        remove={() => { const kept = rules.filter(r => r !== rule); change(kept); select(kept[0]?.key ?? ""); }} />
    </fieldset>}
    <div className={card}>
      <Choice label="Temporary scenario" empty="Saved records only" items={shape.categories} value={scenario?.category}
        set={category => { reset(); setScenario(category ? { category, name: "Test scenario", key: scenarioKey, values: {}, evidence: {} } : null); }} />
      {scenario && fieldsFor(shape, scenario.category).filter(f => !f.formula).map(f =>
        <ValueInput attr={f} key={f.key} entries={data.draft.records} label={"Scenario / " + f.name} value={scenario.values[f.key]}
          set={v => {
            reset();
            const values = { ...scenario.values };
            if (v === undefined) delete values[f.key]; else values[f.key] = v;
            setScenario({ ...scenario, values });
          }} />)}
    </div>
    <Button onClick={() => { publish.reset(); test.mutate(); }}>{latest ? "Preview rules" : "Test saved rules"}</Button>
    {test.error && <p role="alert">{test.error.message}</p>}
    {result && <div className={card}>
      <h3 className="font-semibold">Rule review</h3>
      <p>{rules.length} rules / {rules.map(r => r.title).join(", ") || "All rules removed"}</p>
      <Results report={result} rules={rules} />
      {"confirmation" in result && <>
        <p>Publish the complete draft as a new release. The temporary scenario will be discarded.</p>
        <Button disabled={result.conflicts.some(c => c.blocking) || publish.isError}
          onClick={() => publish.mutate(result.confirmation)}>Publish rules</Button>
      </>}
      {publish.error && <p role="alert">{publish.error.message}</p>}
    </div>}
  </fieldset>;
}

export function RuleBuilder(props: Props) {
  const [open, setOpen] = useState(false);
  const data = useQuery({ queryKey: ["structure", props.id], queryFn: () => structures.inspect(props.id), enabled: open });
  const review = useQuery({ queryKey: ["rules", props.id], queryFn: () => ruleApi.review(props.id), enabled: open });
  return <details className="space-y-4 rounded-xl border border-rule bg-sheet p-5" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-display text-xl font-semibold text-ink">Rules and scenarios</summary>
    {(data.error || review.error) && <p role="alert">{(data.error ?? review.error)?.message}</p>}
    {(data.isPending || review.isPending) && <p>Loading rules...</p>}
    {data.data && review.data && <Editor {...props} data={data.data} initial={review.data} />}
  </details>;
}
