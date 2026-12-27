import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, projectsApi } from "@/lib/api";
import { Button } from "@/components/ui/button";
import type { ProviderInfo } from "@/lib/api/settings";

type Grant = {
  provider: string; operation: string; model: string; task: string; background: boolean;
  manuscript: boolean; source: boolean; billing: string; fixed: number; input_rate: number; output_rate: number;
};
type Limit = { period: string; amount: number; provider: string; agent: string; task: string; mode: string };
type Policy = { revision: number; grants: Grant[]; limits: Limit[]; override: string };
type Attempt = { id: string; created_at: string; status: string; detail: Omit<Grant, "background"> & {
  mode: string; reason?: string; estimate: number | null; cost: number | null; held: number;
  agent: string; run: string; input?: number; output?: number; override_used?: boolean; override?: string;
} };
type Dashboard = { policy: Policy; spent: number[]; history: Attempt[] };

const usd = (n: number | null) => n == null ? "Unknown" : "$" + (n / 1e6).toLocaleString("en-US", {
  minimumFractionDigits: 2, maximumFractionDigits: 6,
});
const money = (v: string) => Math.round(Number(v) * 1e6);
const field = "block w-full min-w-0 rounded-lg border border-rule bg-paper p-2 text-sm text-ink";
const action = "font-semibold text-gall underline disabled:opacity-50";
const mode = (bg: boolean) => bg ? "background" : "interactive";

export function UsagePanel({ providers }: { providers: ProviderInfo[] }) {
  const [open, setOpen] = useState(false);
  const [scope, setScope] = useState("studio");
  const projects = useQuery({ queryKey: ["projects"], queryFn: projectsApi.list, enabled: open });
  // An early native toggle can finish before React subscribes. Read it on attachment.
  return <details className="mt-6 rounded-2xl border border-rule p-5 text-sm text-body"
    suppressHydrationWarning ref={node => { if (node?.open) setOpen(true); }}
    onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-semibold text-ink">Permissions and spending</summary>
    {open && <>
      <p className="my-3">Processing starts off. Approve each operation separately. Queued jobs, including agent runs,
        use background access. Library vision and translation use the studio budget. Book research uses the selected book budget. Private notes stay local.</p>
      <label>Workspace<select className={field} value={scope} onChange={e => setScope(e.target.value)}>
        <option value="studio">Studio tests, playground and library processing</option>
        {projects.data?.map(p => <option key={p.id} value={p.id}>{p.title}</option>)}
      </select></label>
      {projects.isError && <p role="alert">Could not load books.</p>}
      <Controls key={scope} scope={scope} providers={providers} />
    </>}
  </details>;
}

function Controls({ scope, providers }: { scope: string; providers: ProviderInfo[] }) {
  const path = "/settings/usage/" + scope;
  const qc = useQueryClient();
  const view = useQuery({ queryKey: [path], queryFn: () => api.get<Dashboard>(path), refetchInterval: 15000 });
  const save = useMutation({
    mutationFn: (body: Policy) => api.put<Policy>(path, body),
    onSettled: () => qc.invalidateQueries({ queryKey: [path] }),
  });
  const studio = scope === "studio";
  const [op, setOp] = useState(studio ? "test" : "text");
  const [billing, setBilling] = useState("metered");
  const [pricing, setPricing] = useState("fixed");
  if (!view.data) return <p>{view.isError ? "Unable to load permissions." : "Loading permissions…"}</p>;
  const { policy, history, spent } = view.data;
  const { grants, limits } = policy;
  const update = (patch: Partial<Policy>) => save.mutate({ ...policy, ...patch });
  const submit = (fn: (get: (name: string) => string) => void) => (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    fn(name => String(form.get(name) ?? "").trim());
  };
  const text = ["test", "text", "playground", "translation"].includes(op);
  const routes = op === "web" ? ["browser", "duckduckgo", "brave", "tavily"] :
    op === "audio" ? ["openai", "elevenlabs"] : op === "embedding" ? ["ollama", "openai"] :
    op === "vision" ? ["ollama", "openai"] :
    op === "image" ? ["openai", "gemini", "runway", "higgsfield", "google_flow"] :
    providers.filter(p => p.operations?.text).map(p => p.id);
  return <div className="mt-4 space-y-4">
    {save.isError && <p role="alert">{save.error.message}</p>}
    <fieldset disabled={save.isPending} className="grid gap-6 md:grid-cols-2">
      <section>
        <h3 className="font-semibold text-ink">1. Spending limits</h3>
        <p className="my-2 text-xs">All matching limits apply, including active reservations. Periods reset at midnight UTC.
          Weeks start on Monday. Metered calls require a matching limit.</p>
        {limits.map((l, i) => <div key={i} className="my-3 border-b border-rule pb-2">
          <p>{[l.provider, l.agent, l.task, l.mode].filter(Boolean).join(" · ") || "All spending"} · {l.period}</p>
          {usd(spent[i])} of {usd(l.amount)}{" "}
          <button className={action} onClick={() => update({ limits: limits.filter((_, n) => i !== n) })}>Remove</button>
          {spent[i] >= l.amount * 0.8 && <p role="alert">{spent[i] >= l.amount ? "Limit reached" : "80% of limit reached"}</p>}
        </div>)}
        <form className="grid gap-2" onSubmit={submit(get => update({ limits: [...limits, {
          period: get("period"), amount: money(get("amount")), provider: get("provider"),
          mode: get("mode"), agent: get("agent"), task: get("task"),
        }] }))}>
          <label>Limit in USD<input className={field} name="amount" type="number" step="0.000001" min="0.000001" required /></label>
          <label>Period<select name="period" className={field}>
            <option value="day">Daily</option><option value="week">Weekly</option><option value="month">Monthly</option>
          </select></label>
          <label>Applies to<select name="mode" className={field}>
            <option value="">All activity</option><option value="interactive">Interactive</option>
            {!studio && <option value="background">Background</option>}
          </select></label>
          <label>Provider ID<input name="provider" className={field} placeholder="All providers" /></label>
          {!studio && <>
            <label>Agent ID<input name="agent" className={field} placeholder="All agents" /></label>
            <label>Task ID<input name="task" className={field} placeholder="All tasks" /></label>
          </>}
          <Button type="submit" size="sm">Add limit</Button>
        </form>
      </section>
      <section>
        <h3 className="font-semibold text-ink">2. Processing access</h3>
        {!grants.length && <p className="my-2">No operations approved.</p>}
        {grants.map((g, i) => <div key={i} className="my-3 border-b border-rule pb-2">
          <p>{g.provider} · {g.operation} · {mode(g.background)} · {g.task || "all tasks"} · {g.model || "any model"}</p>
          <p>{g.billing} {g.billing === "metered" && (g.fixed ? usd(g.fixed) + " per call" :
            usd(g.input_rate) + " in / " + usd(g.output_rate) + " out per million")}</p>
          {g.manuscript && "Manuscript · "}{g.source && "Sources · "}
          <button className={action} onClick={() => update({ grants: grants.filter((_, n) => i !== n) })}>Revoke</button>
        </div>)}
        <form key={grants.length} className="grid gap-2" onSubmit={submit(get => update({ grants: [...grants, {
          operation: op, provider: get("route"), billing, task: get("task"), model: get("model"),
          background: !!get("background"), manuscript: !!get("manuscript"), source: !!get("source"),
          fixed: money(get("fixed")), input_rate: money(get("input")), output_rate: money(get("output")),
        }] }))}>
          <label>Operation<select className={field} value={op} onChange={e => {
            setOp(e.target.value); setBilling("metered"); setPricing("fixed");
          }}>
            {(studio ? ["test", "playground", "vision", "translation"] : ["text", "vision", "translation", "image", "audio", "embedding", "web"]).map(o =>
              <option key={o}>{o}</option>)}
          </select></label>
          <label>Provider<select key={op} name="route" className={field} required defaultValue="">
            <option value="">Choose provider</option>
            {routes.map(id => <option key={id}>{id}</option>)}
          </select></label>
          {!studio && <label>Restrict to task<input name="task" className={field} placeholder="All tasks" /></label>}
          {op !== "web" && <label>Model ID<input name="model" className={field} placeholder="Any model"
            required={op === "translation" || op === "vision" || (text && billing === "metered" && pricing === "tokens")} /></label>}
          <label>Billing<select className={field} value={billing} onChange={e => setBilling(e.target.value)}>
            <option value="metered">Metered</option>
            {text && <option value="subscription">CLI subscription</option>}
            {(text || op === "embedding" || op === "vision") && <option value="local">Local Ollama</option>}
            {op === "web" && <option value="free">Browser or DuckDuckGo</option>}
          </select></label>
          {billing === "metered" && <>
            {text && <label>Pricing<select className={field} value={pricing} onChange={e => setPricing(e.target.value)}>
              <option value="fixed">Per request</option><option value="tokens">Per million tokens</option>
            </select></label>}
            {(pricing === "tokens" ? ["input", "output"] : ["fixed"]).map(n => <label key={n}>
              {n === "fixed" ? "Conservative cost per call" : n + " price per million"} in USD
              <input className={field} name={n} type="number" min="0.000001" step="0.000001" required /></label>)}
          </>}
          {!studio && op !== "vision" && op !== "translation" && <label><input type="checkbox" name="background" /> Approve background only</label>}
          {op !== "test" && <>
            <p className="text-xs">Mixed prompts require both permissions. Each approval covers one execution mode.</p>
            {(!studio || op !== "translation") && <label><input type="checkbox" name="manuscript" /> Allow manuscript content</label>}
            <label><input type="checkbox" name="source" /> Allow source material</label>
          </>}
          <Button type="submit" size="sm">Approve operation</Button>
        </form>
      </section>
    </fieldset>
    <h3 className="font-semibold text-ink">Recent activity</h3>
    <p className="text-xs">Unknown charges keep their reservation. CLI subscriptions are tracked separately.
      Estimates use your prices. The provider’s invoice may differ.</p>
    {policy.override && <button className={action} disabled={save.isPending}
      onClick={() => update({ override: "" })}>Cancel pending one-time override</button>}
    <div className="max-h-80 overflow-auto">
      {history.map(({ id, created_at, status, detail: d }) => <div key={id} className="border-t border-rule py-3 text-xs">
        <p>{created_at.slice(0, 19).replace("T", " ")} UTC · {d.provider} {d.model} · {d.operation} · {d.mode} · {d.task} · {status}</p>
        <p>{d.agent && "Agent " + d.agent + " · "}{d.run && "Run " + d.run + " · "}
          {d.manuscript && "Manuscript · "}{d.source && "Sources · "}{d.billing} {d.override && "· Override used"}</p>
        <p>Estimated {usd(d.estimate)} · Cost {usd(d.cost)} · Against budget {usd(d.held)} · Tokens {d.input ?? "?"} in / {d.output ?? "?"} out</p>
        {d.reason && <p>{d.reason}</p>}
        {d.reason === "Budget exceeded" && !d.override_used && !policy.override &&
          <button disabled={save.isPending} className={action} onClick={() => update({ override: id })}>
            Allow next matching {usd(d.estimate)} attempt over budget once
          </button>}
      </div>)}
      {!history.length && <p>No attempts recorded.</p>}
    </div>
  </div>;
}
