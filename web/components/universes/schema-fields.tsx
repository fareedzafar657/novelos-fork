import { Button } from "@/components/ui/button";
import { Field, Input, Textarea, inputClass } from "@/components/ui/field";
import { fieldsFor, type Attribute, type Category, type Entry, type Scalar, type Structure } from "@/lib/api/structure";

type Named = { key: string; name: string };
export function Choice({ label, value, items, set, empty = "Choose" }: {
  label: string; value?: string; items: Named[]; set: (key: string) => void; empty?: string;
}) {
  return <Field label={label}>
    <select className={inputClass} value={value ?? ""} onChange={e => set(e.target.value)}>
      <option value="">{empty}</option>
      {value && !items.some(i => i.key === value) && <option value={value}>Missing / {value}</option>}
      {items.map(i => <option key={i.key} value={i.key}>{i.name || i.key}</option>)}
    </select>
  </Field>;
}

export const newKey = () => "u" + Array.from(crypto.getRandomValues(new Uint8Array(12)), b => b.toString(16).padStart(2, "0")).join("");
export const grid = "grid gap-3 sm:grid-cols-2";
export const card = "space-y-3 rounded-lg border border-rule bg-paper p-3";

export function ValueInput({ attr, value, set, entries, label }: {
  attr: Attribute; value?: Scalar; set: (v?: Scalar) => void; entries: Entry[]; label: string;
}) {
  if (attr.kind === "reference")
    return <Choice label={label} items={entries} value={String(value ?? "")} empty="Unknown" set={v => set(v || undefined)} />;
  if (attr.kind === "boolean")
    return <Choice label={label} items={[{ key: "true", name: "Yes" }, { key: "false", name: "No" }]}
      value={String(value ?? "")} empty="Unknown" set={v => set(v ? v === "true" : undefined)} />;
  return <Field label={label}><Input type={attr.kind === "number" ? "number" : "text"} step="any"
    placeholder="Unknown" value={String(value ?? "")} onChange={e => set(e.target.value === "" ? undefined :
      attr.kind === "number" ? Number(e.target.value) : e.target.value)} /></Field>;
}

function FieldEditor({ attr: f, fields, categories, update, remove }: {
  attr: Attribute; fields: Attribute[]; categories: Category[]; update: (data: Partial<Attribute>) => void; remove: () => void;
}) {
  const numbers = fields.filter(a => a.kind === "number" && a.key !== f.key);
  const sources = fields.filter(a => a.key !== f.key && a.kind !== "reference");
  const dep = sources.find(a => a.key === f.when?.field);
  const formula = f.formula;
  return <div className={card}>
    <div className={grid}>
      <Field label="Field name"><Input value={f.name} maxLength={120} onChange={e => update({ name: e.target.value })} /></Field>
      <Field label="Value type"><select className={inputClass} value={f.kind}
        onChange={e => update({ kind: e.target.value as Attribute["kind"], target: undefined, formula: undefined,
          minimum: undefined, maximum: undefined })}>
        <option value="text">Text</option><option value="number">Number</option>
        <option value="boolean">Yes or no</option><option value="reference">Relationship</option>
      </select></Field>
    </div>
    <Field label="Meaning"><Input value={f.description ?? ""} maxLength={500} onChange={e => update({ description: e.target.value })} /></Field>
    <label className="block"><input type="checkbox" checked={!!f.required} onChange={e => update({ required: e.target.checked })} /> Required</label>
    {f.kind === "reference" && <Choice label="Related category" items={categories} value={f.target} set={target => update({ target })} />}
    {f.kind === "number" && <>
      <div className={grid}>{(["minimum", "maximum"] as const).map(bound =>
        <Field label={bound === "minimum" ? "Minimum" : "Maximum"} key={bound}>
          <Input type="number" step="any" value={f[bound] ?? ""}
            onChange={e => update({ [bound]: e.target.value === "" ? undefined : Number(e.target.value) })} />
        </Field>)}</div>
      <label className="block"><input type="checkbox" checked={!!formula}
        onChange={e => update({ formula: e.target.checked ? { left: "", op: "+", right: "" } : undefined })} /> Calculate from two numeric fields</label>
      {formula && <div className="grid gap-2 sm:grid-cols-[1fr_5rem_1fr]">
        <Choice label="Left field" items={numbers} value={formula.left} set={left => update({ formula: { ...formula, left } })} />
        <Field label="Operator"><select className={inputClass} value={formula.op}
          onChange={e => update({ formula: { ...formula, op: e.target.value as typeof formula.op } })}>
          {["+", "-", "*", "/"].map(op => <option key={op}>{op}</option>)}
        </select></Field>
        <Choice label="Right field" items={numbers} value={formula.right} set={right => update({ formula: { ...formula, right } })} />
      </div>}
    </>}
    <div className={grid}>
      <Choice label="Applies when" empty="Always" items={sources} value={f.when?.field}
        set={field => update({ when: field ? { field, equals: "" } : undefined })} />
      {dep && <ValueInput label="Equals" attr={dep} value={f.when?.equals} entries={[]}
        set={v => update({ when: { field: dep.key, equals: v ?? "" } })} />}
    </div>
    <Button size="sm" variant="ghost" onClick={remove}>Remove field</Button>
  </div>;
}

export function Categories({ shape, change }: { shape: Structure; change: (shape: Structure) => void }) {
  const types = shape.categories;
  return <div className="space-y-3">
    <p>Rename in place to keep values. For a split, add categories and reassign individual records.</p>
    {types.map((t, i) => {
      const patch = (data: Partial<Category>) => change({ categories: types.map(c => c === t ? { ...t, ...data } : c) });
      const fields = fieldsFor(shape, t.key);
      return <details key={t.key} className={card}>
        <summary className="cursor-pointer font-semibold">{t.name || "New category " + (i + 1)} / {fields.length} fields</summary>
        <div className={grid}>
          <Field label="Category name"><Input value={t.name} maxLength={120} onChange={e => patch({ name: e.target.value })} /></Field>
          <Choice label="Inherits from" empty="No parent" items={types.filter(c => c !== t)} value={t.parent}
            set={parent => patch({ parent: parent || undefined })} />
        </div>
        <Field label="Category description"><Textarea value={t.description ?? ""} maxLength={500}
          onChange={e => patch({ description: e.target.value })} /></Field>
        {t.parent && <p>Inherited fields / {fields.filter(f => !t.fields.includes(f)).map(f => f.name).join(", ") || "None"}</p>}
        {t.fields.map(f => <FieldEditor key={f.key} attr={f} categories={types} fields={fields}
          update={patchField => patch({ fields: t.fields.map(a => a === f ? { ...a, ...patchField } : a) })}
          remove={() => patch({ fields: t.fields.filter(a => a !== f) })} />)}
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" size="sm" onClick={() => patch({ fields: [...t.fields, { key: newKey(), name: "", kind: "text" }] })}>Add field</Button>
          <Button variant="ghost" size="sm" onClick={() => change({ categories: types.filter(c => c !== t) })}>Remove category</Button>
        </div>
      </details>;
    })}
    <Button variant="secondary" size="sm" onClick={() => change({ categories: [...types, { key: newKey(), name: "", fields: [] }] })}>Add category</Button>
  </div>;
}

export function Records({ shape, records, originals, change }: {
  shape: Structure; records: Entry[]; originals: Entry[]; change: (rows: Entry[]) => void;
}) {
  return <div className="space-y-3">
    <p>Leave unknown values blank. Required values stay pending. Preview calculates active fields and checks references.</p>
    {records.map((r, i) => {
      const patch = (data: Partial<Entry>) => change(records.map(c => c === r ? { ...r, ...data } : c));
      return <details key={r.key} className={card}>
        <summary className="cursor-pointer font-semibold">{r.name || "New record " + (i + 1)}</summary>
        <div className={grid}>
          <Field label="Record name"><Input value={r.name} maxLength={120} onChange={e => patch({ name: e.target.value })} /></Field>
          <Choice label="Record category" items={shape.categories} value={r.category} set={category => patch({ category })} />
        </div>
        {fieldsFor(shape, r.category).filter(f => !f.formula).map(f => <div key={f.key} className={grid}>
          <ValueInput attr={f} entries={records} label={f.name + (f.required ? " (required)" : "")}
            value={r.values[f.key]} set={v => {
              const values = { ...r.values }, evidence = { ...r.evidence };
              delete evidence[f.key];
              if (v === undefined) delete values[f.key]; else values[f.key] = v;
              patch({ values, evidence });
            }} />
          {r.values[f.key] !== undefined && <Field label="Evidence or source locator">
            <Input maxLength={1000} value={r.evidence[f.key] ?? ""} onChange={e => {
              const evidence = { ...r.evidence };
              if (e.target.value) evidence[f.key] = e.target.value; else delete evidence[f.key];
              patch({ evidence });
            }} />
          </Field>}
        </div>)}
        {!originals.some(o => o.key === r.key) && <Button size="sm" variant="ghost"
          onClick={() => change(records.filter(c => c !== r))}>Discard new record</Button>}
      </details>;
    })}
    <Button variant="secondary" size="sm" disabled={!shape.categories.length}
      onClick={() => change([...records, { key: newKey(), category: shape.categories[0].key, name: "", values: {}, evidence: {} }])}>
      Add record
    </Button>
  </div>;
}
