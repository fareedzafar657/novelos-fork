"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { qk } from "@/lib/api";
import { languages } from "@/lib/api/languages";
import { evidence, type Claim, type Facts, type Rule } from "@/lib/api/releases";
import { sources } from "@/lib/api/sources";
import type { Detail } from "@/lib/api/universes";

const box = "min-w-0 space-y-3 rounded-xl border border-rule bg-sheet p-4 break-words";
const row = "flex flex-wrap items-center gap-2";
const grid = "grid min-w-0 gap-3 sm:grid-cols-2";
const field = "mt-1 block w-full min-w-0 rounded-md border border-rule bg-paper p-2 text-ink";
const summary = "cursor-pointer font-semibold text-ink";
type Payload = Record<string, unknown>;
type Send = (body: Payload) => void;

function Citation({ item }: { item: Claim }) {
  const last = item.decisions.at(-1);
  return <div className="min-w-0">
    <strong>{item.value}</strong> · {item.basis} · {item.direct ? "direct" : "indirect"} · {item.quality}%
    <p className="text-xs">{item.title} / {item.family} / {item.edition} r{item.revision} / {item.position} {item.language}
      {" · origin "}{item.origin.slice(0, 8)}{item.copied_from && " · copy"}{item.replaces && " · correction"}
      {item.translation && " · translated"}{item.unseen && " · unseen original " + item.unseen}</p>
    {item.aliases.length > 0 && <p>Also known as {item.aliases.join(", ")}</p>}
    {last ? <details><summary className="cursor-pointer text-xs">{last.action} · {last.method}</summary>
      {item.decisions.map((d, n) => <p key={n}>{d.action} ({d.method}) · {d.reason} · {d.at}</p>)}</details> : <small>Pending review</small>}
  </div>;
}

function Accounts({ facts, choose, local }: { facts: Facts; choose?: Send; local?: boolean }) {
  return Object.values(facts).map(f => <details key={f.fact} className={box}>
    <summary className={summary}>{f.domain} / {f.subject} / {f.attribute} — {f.value ?? "Unresolved"}
      {" · "}{f.status}{f.conflict && " · conflict"}{f.override && " · book exception"}</summary>
    <p>{f.support} independent primary sources · {f.reason}</p>
    {f.override && <p>In this book only · {f.override.value} — {f.override.reason}</p>}
    {f.accounts.map(i => <div className={row} key={i.id}>
      <Citation item={i} />
      {choose && (local || i.basis !== "fanon") && <Button size="sm" variant="secondary"
        onClick={() => choose({ fact: f.fact, claim: i.id })}>{i.id === f.selected ? "Keep this account" : "Prefer this account"}</Button>}
    </div>)}
    {choose && <Button size="sm" variant="ghost" onClick={() => choose({ fact: f.fact, claim: "" })}>
      {local ? "Clear book preference and exception" : "Restore domain ranking"}</Button>}
    {choose && local && <form className={row} onSubmit={e => {
      e.preventDefault();
      choose({ fact: f.fact, value: new FormData(e.currentTarget).get("exception") });
    }}>
      <label>Intentional deviation<input className={field} name="exception" required maxLength={600} /></label>
      <Button type="submit" size="sm">Save for this book</Button>
    </form>}
  </details>);
}

function Authority({ rules, send, local }: { rules: Rule[]; send: Send; local?: boolean }) {
  return <details className={box}>
    <summary className={summary}>Domain authority · {rules.length} custom rules</summary>
    <p>Official sources start at 80, others at 20. Equal ranks with conflicting values require review.</p>
    {rules.map(r => <p key={r.family + r.domain}>{r.domain} / {r.family} · rank {r.rank}
      {r.automatic && " · auto-approve from " + r.automatic + "%"}</p>)}
    <form className={grid} onSubmit={e => {
      e.preventDefault();
      const f = new FormData(e.currentTarget);
      send({ rule: { domain: f.get("domain"), family: f.get("family"), rank: Number(f.get("rank")),
        automatic: Number(f.get("minimum")) || null } });
    }}>
      <label>Rule domain<input className={field} name="domain" required /></label>
      <label>Source family<select name="family" className={field}>
        {["manga", "guide", "official", "wiki", "fan compilation", "original", "other"].map(n => <option key={n}>{n}</option>)}
      </select></label>
      <label>Rank<input className={field} name="rank" type="number" min={0} max={100} required defaultValue={80} /></label>
      {!local && <label>Auto-approve direct official text from % (optional)
        <input className={field} name="minimum" type="number" min={1} max={100} /></label>}
      <Button type="submit" size="sm">Save ranking</Button>
    </form>
    {local && <Button size="sm" variant="ghost" onClick={() => send({})}>Inherit library rankings</Button>}
  </details>;
}

function Proposal({ uid, claims, submit }: { uid: string; claims: Claim[]; submit: Send }) {
  const root = "/sources/library/" + uid;
  const [receipt, select] = useState("");
  const [unit, locate] = useState("");
  const list = useQuery({ queryKey: ["evidence", root], queryFn: () => sources.list(root), gcTime: 0 });
  const units = useQuery({ queryKey: ["evidence", root, receipt], enabled: !!list.data?.find(r => r.id === receipt)?.ready,
    queryFn: () => languages.units(root + "/language", receipt), gcTime: 0 });
  const history = useQuery({ queryKey: ["evidence", root, "history"], enabled: !!unit,
    queryFn: () => languages.history(root + "/language", 0), gcTime: 0 });
  const matches = history.data?.filter(t => !t.provider && !t.stale && t.origin.receipt === receipt && t.origin.unit === unit);
  return <details className={box}>
    <summary className={summary}>Add a claim</summary>
    <a className="underline" href="/sources">Register library sources</a>
    {list.error && <p role="alert">{list.error.message}</p>}
    <form className={grid} onSubmit={e => {
      e.preventDefault();
      const data = Object.fromEntries(new FormData(e.currentTarget));
      submit({ ...data, receipt, unit, quality: Number(data.quality),
        aliases: String(data.aliases).split(",").map(s => s.trim()).filter(Boolean) });
    }}>
      <label>Library source<select className={field} required value={receipt} onChange={e => { select(e.target.value); locate(""); }}>
        <option value="">Choose an edition</option>
        {list.data?.map(i => <option value={i.id} key={i.id}>{i.title} / {i.edition} r{i.revision} / {i.locator}</option>)}
      </select></label>
      <label>Evidence location<select className={field} value={unit} onChange={e => locate(e.target.value)}>
        <option value="">Registered locator</option>
        {units.data?.map(i => <option key={i.unit} value={i.unit}>{i.locator} · {i.text.slice(0, 70)}</option>)}
      </select></label>
      {unit && <p className="max-h-36 overflow-auto">{units.data?.find(i => i.unit === unit)?.text}</p>}
      {!!matches?.length && <label>Translation<select name="translation" className={field}>
        <option value="">Original</option>{matches.map(t => <option key={t.id} value={t.id}>{t.alternative.slice(0, 80)}</option>)}
      </select></label>}
      {["Domain", "Subject", "Attribute", "Value", "Aliases", "Unseen original"].map(label =>
        <label key={label}>{label}{label === "Aliases" && " (comma separated)"}
          <input className={field} name={label.startsWith("Unseen") ? "unseen" : label.toLowerCase()}
            required={["Subject", "Domain", "Attribute", "Value"].includes(label)} />
        </label>)}
      <label>Basis<select name="basis" className={field}>
        {["explicit", "inferred", "estimated", "summary", "fanon", "retcon"].map(n => <option key={n}>{n}</option>)}
      </select></label>
      <label>Evidence quality %<input className={field} type="number" min="0" max="100" name="quality" required /></label>
      {["copied_from", "replaces"].map(name => <label key={name}>{name === "replaces" ? "Corrects" : "Copied from"}
        <select name={name} className={field}><option value="">None</option>
          {claims.filter(i => name === "copied_from" || i.decisions.at(-1)?.action === "approve").map(i =>
            <option value={i.id} key={i.id}>{i.subject} / {i.attribute} / {i.value} · {i.title} {i.edition}</option>)}
        </select></label>)}
      <Button type="submit">Submit claim</Button>
    </form>
  </details>;
}

function Changes({ ids, before, after, select }: { ids: string[]; before: Facts; after: Facts; select?: (id: string) => void }) {
  return ids.map(id => {
    const item = after[id] ?? before[id];
    return <div key={id} className={row}>
      <p>{item.subject} / {item.attribute} · {before[id]?.value ?? "—"} → {after[id]?.value ?? "—"}</p>
      {select && <Button size="sm" variant="secondary" onClick={() => select(id)}>Adopt only this change</Button>}
    </div>;
  });
}

function Reason({ value, set }: { value: string; set: (s: string) => void }) {
  return <label className="block">Reason for this decision
    <input className={field} value={value} onChange={e => set(e.target.value)} maxLength={600} />
  </label>;
}

export function ClaimReview({ release, saved }: { release: Detail; saved: (d: Detail) => Promise<void> }) {
  const [open, toggle] = useState(false);
  return <details className={box} onToggle={e => toggle(e.currentTarget.open)}>
    <summary className={summary}>Claims and evidence · v{release.number}</summary>
    {open && <Review release={release} saved={saved} />}
  </details>;
}

function Review({ release, saved }: { release: Detail; saved: (d: Detail) => Promise<void> }) {
  const uid = release.universe_id;
  const client = useQueryClient();
  const [reason, set] = useState("");
  const [ids, pick] = useState<string[]>([]);
  const inbox = useQuery({ queryKey: ["evidence", uid], queryFn: () => evidence.inbox(uid), gcTime: 0 });
  const view = useQuery({ queryKey: ["evidence", "view", release.id], queryFn: () => evidence.view(release.id), gcTime: 0 });
  const data = inbox.data;
  const write = useMutation({
    mutationFn: async ({ kind, body }: { kind: string; body: Payload }) => {
      const args = { ...body, confirmation: data?.confirmation, reason };
      if (kind === "submit") await evidence.submit(uid, body);
      if (kind === "policy") await evidence.policy(uid, args);
      if (kind === "decide") await evidence.decide(uid, args);
      if (kind === "publish") await saved(await evidence.publish(uid, args));
    },
    onSuccess: async () => {
      pick([]); set("");
      await client.invalidateQueries({ queryKey: ["evidence"] });
    },
  });
  const error = write.error ?? view.error ?? inbox.error;
  const facts = view.data;
  return <>
    {error && <p role="alert">{error.message} <button className="underline" onClick={() => {
      write.reset(); pick([]); void client.invalidateQueries({ queryKey: ["evidence"] });
    }}>Reload evidence</button></p>}
    {facts && <details>
      <summary className={summary}>Published facts · {Object.keys(facts.facts).length} · {facts.unavailable} unavailable claims</summary>
      <p>Policy v{facts.manifest.policy} · {facts.manifest.published} {facts.manifest.reason}</p>
      <Accounts facts={facts.facts} />
    </details>}
    {data && data.base !== release.id && <p>Open the latest release to review new claims.</p>}
    {data?.base === release.id && <fieldset disabled={write.isPending} className="min-w-0 space-y-3">
      <Proposal uid={uid} claims={data.claims} submit={body => write.mutate({ kind: "submit", body })} />
      <h3 className="label">Review queue · {data.claims.length}</h3>
      <div className="max-h-80 space-y-3 overflow-auto">
        {data.claims.map(i => <div className="flex gap-3" key={i.id}>
          <input type="checkbox" aria-label={"Review " + i.subject + " " + i.attribute + " " + i.value}
            checked={ids.includes(i.id)} onChange={e => pick(e.target.checked ? [...ids, i.id] : ids.filter(id => id !== i.id))} />
          <div className="min-w-0"><p>{i.domain} / {i.subject} / {i.attribute}</p><Citation item={i} /></div>
        </div>)}
      </div>
      <Reason value={reason} set={set} />
      <fieldset className="min-w-0 space-y-3" disabled={!reason.trim()}>
        <div className={row}>{["approve", "defer", "reject"].map(action =>
          <Button size="sm" variant="secondary" key={action} disabled={!ids.length}
            onClick={() => write.mutate({ kind: "decide", body: { action, ids } })}>{action} ({ids.length})</Button>)}</div>
        <Authority rules={data.policy.rules} send={body => write.mutate({ kind: "policy", body })} />
        <h3 className="label">Release preview · {data.changes.length} changed facts</h3>
        <Changes ids={data.changes} before={data.before} after={data.after} />
        <Accounts facts={data.after} choose={body => write.mutate({ kind: "policy", body })} />
        <Button disabled={!data.dirty} onClick={() => write.mutate({ kind: "publish", body: {} })}>Publish evidence release</Button>
      </fieldset>
    </fieldset>}
  </>;
}

export function BookEvidence({ pid }: { pid: string }) {
  const client = useQueryClient();
  const [reason, set] = useState("");
  const query = useQuery({ queryKey: ["evidence", "book", pid], queryFn: () => evidence.impact(pid), gcTime: 0 });
  const data = query.data;
  const write = useMutation({
    mutationFn: (body: Payload) => evidence.apply(pid, { ...body, reason, confirmation: data?.confirmation }),
    onSuccess: async result => {
      client.setQueryData(["evidence", "book", pid], result);
      set("");
      await Promise.all([client.invalidateQueries({ queryKey: qk.projects }), client.invalidateQueries({ queryKey: qk.project(pid) })]);
    },
  });
  if (!data || query.error) return <p>{query.error?.message ?? "Checking releases…"}</p>;
  const prefs = data.preferences;
  const newer = data.latest !== data.current;
  const lastUpdate = prefs.history?.slice().reverse().find(h => ["automatic", "adopt", "relink"].includes(h.action));
  return <details className={box}>
    <summary className={summary}>Book evidence · {data.mode} · v{data.number}
      {!newer && lastUpdate?.action === "automatic" && " · automatically updated"}
      {newer && " → v" + data.target + (prefs.deferred === data.latest ? " deferred" : " available")}</summary>
    <p>Automatic follows new evidence releases. Manual lets you choose individual changes. Pinned keeps this release.</p>
    {write.error && <p role="alert">{write.error.message} <button className="underline" onClick={() => {
      write.reset(); void query.refetch();
    }}>Reload</button></p>}
    {newer && <details><summary className={summary}>Inspect proposed accounts</summary>
      <Accounts facts={Object.fromEntries(data.changes.filter(id => data.proposed[id]).map(id => [id, data.proposed[id]]))} />
    </details>}
    <Reason value={reason} set={set} />
    <fieldset disabled={!reason.trim() || write.isPending} className="min-w-0 space-y-3">
      <div className={row}>{["auto", "manual", "pinned"].map(action =>
        <Button key={action} disabled={data.mode === action || (newer && action === "auto")} size="sm"
          variant="secondary" onClick={() => write.mutate({ action })}>{action}</Button>)}</div>
      {newer && !data.compatible && <p>Open the latest release and preview the full link change to review structural differences.</p>}
      <Changes ids={data.changes} before={data.facts} after={data.proposed} select={data.mode === "manual" && data.compatible
        ? fact => write.mutate({ action: "select", fact }) : undefined} />
      {newer && data.mode !== "pinned" && <div className={row}>
        {data.compatible && <Button size="sm" onClick={() => write.mutate({ action: "adopt" })}>Adopt v{data.target}</Button>}
        <Button variant="secondary" size="sm" onClick={() => write.mutate({ action: "defer" })}>Decide later</Button>
      </div>}
      {Object.keys(prefs.selective ?? {}).map(fact => <Button key={fact} size="sm" variant="secondary"
        onClick={() => write.mutate({ action: "undo", fact })}>Undo adoption · {data.facts[fact]?.attribute ?? "Unavailable"}</Button>)}
      <Authority local rules={prefs.rules ?? []} send={body => write.mutate({ action: body.rule ? "rule" : "inherit", ...body })} />
      <Accounts local facts={data.facts} choose={body => write.mutate({
        action: body.value ? "override" : body.claim ? "prefer" : "reset", ...body,
      })} />
    </fieldset>
    <details><summary className={summary}>Decision history</summary>
      {prefs.history?.map((h, n) => <p key={n}>{h.action} · {h.reason} · {h.at}</p>)}</details>
  </details>;
}
