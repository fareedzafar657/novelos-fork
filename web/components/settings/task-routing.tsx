import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { settingsApi, settingsKeys, type Connection, type ProviderInfo, type TaskRoute } from "@/lib/api/settings";

const field = "w-full rounded-lg border border-rule bg-paper px-3 py-2 text-sm text-ink";
const readable = (value: string) => value.replaceAll("_", " ");

export function TaskRouting({ connections, providers }: { connections: Connection[]; providers: ProviderInfo[] }) {
  const routes = useQuery({ queryKey: settingsKeys.tasks, queryFn: settingsApi.tasks });
  const [task, setTask] = useState("draft");
  const row = routes.data?.find(r => r.task === task);
  const text = connections.filter(c => providers.find(p => p.id === c.provider)?.operations?.text);
  return (
    <section className="mb-9">
      <h2 className="label mb-2">Task defaults</h2>
      <p className="mb-4 text-[13px] leading-relaxed text-body">
        A book’s agent settings come first, followed by the role, task and studio defaults.
        A failed request stays on its chosen provider.
      </p>
      {routes.isError && <p role="alert">Could not load task settings.</p>}
      {row && <>
        <label className="block text-xs text-body">Task
          <select className={field} value={task} onChange={e => setTask(e.target.value)}>
            {routes.data?.map(r => <option key={r.task} value={r.task}>
              {readable(r.task)}{r.provider ? " · " + r.provider : ""}
            </option>)}
          </select>
        </label>
        <TaskEditor key={JSON.stringify(row)} row={row} connections={text} providers={providers} />
      </>}
    </section>
  );
}

function TaskEditor({ row, connections, providers }: {
  row: TaskRoute; connections: Connection[]; providers: ProviderInfo[];
}) {
  const qc = useQueryClient();
  const [provider, setProvider] = useState(row.provider);
  const [model, setModel] = useState(row.model);
  const conn = connections.find(c => c.provider === provider);
  const ops = providers.find(p => p.id === provider)?.operations;
  const save = useMutation({
    mutationFn: () => settingsApi.saveTask({ task: row.task, provider, model: model.trim() }),
    onSuccess: rows => qc.setQueryData(settingsKeys.tasks, rows),
  });
  const models = useQuery({
    queryKey: settingsKeys.models(conn?.id ?? "none"), queryFn: () => settingsApi.models(conn!.id),
    enabled: false, retry: false,
  });
  return (
    <form className="mt-3 grid gap-3 text-xs text-body" onSubmit={e => { e.preventDefault(); save.mutate(); }}>
      <label>Text connection
        <select className={field} value={provider} onChange={e => { setProvider(e.target.value); setModel(""); }}>
          <option value="">Use studio default</option>
          {provider && !conn && <option value={provider}>Unavailable · {provider}</option>}
          {connections.map(c => <option key={c.id} value={c.provider}>{c.label}</option>)}
        </select>
      </label>
      {conn && ops && <>
        {ops.model_override && <label>Model override
          <input className={field} value={model} list="task-models" placeholder={conn.default_model || "Provider default"}
            onChange={e => setModel(e.target.value)} />
          <datalist id="task-models">{models.data?.models.map(m => <option key={m.id} value={m.id} />)}</datalist>
        </label>}
        {ops.models === "unsupported" ? <p>Model discovery unavailable. {ops.model_override ? "Enter a model ID or leave it blank." : "The CLI selects its model."}</p> :
          <button type="button" className="justify-self-start font-semibold text-gall" disabled={models.isFetching}
            onClick={() => void models.refetch()}>{models.isFetching ? "Loading…" : ops.models === "presets" ? "Show model presets" : "Load available models"}</button>}
        {(models.isError || models.data?.error) && <p role="alert">{models.data?.error || "Model lookup failed."}</p>}
        {models.data?.ok && <p>{models.data.models.length} {ops.models === "presets" ? "presets" : "models"} available in the model field.</p>}
        <p>Streaming · {ops.streaming} · Temperature {ops.temperature ? "supported" : "unsupported"}<br />
          Context limit · {ops.context_tokens ?? "unknown"}<br />
          Vision · {ops.vision} · OCR · {ops.ocr} · Embeddings · {ops.embeddings}
        </p>
      </>}
      {save.error && <p role="alert">{save.error.message}</p>}
      <Button type="submit" size="sm" disabled={save.isPending || (!!provider && !conn) || (provider === row.provider && model === row.model)}>
        {save.isPending ? "Saving…" : "Save task default"}
      </Button>
    </form>
  );
}

export function ConnectionStatus({ conn, provider }: { conn: Connection; provider: ProviderInfo }) {
  const login = useMutation({ mutationFn: () => settingsApi.loginStatus(conn.id) });
  const details = conn.diagnostics;
  if (!details || !provider.operations?.text) return null;
  const status = login.isError ? "unknown" : login.data?.login ?? details.login;
  return (
    <div className="mt-1 text-xs leading-relaxed text-muted" aria-live="polite">
      {details.detection !== "n/a" ? <>
        CLI {details.detection} · Sign-in {provider.operations.login_check ? readable(status) : "check unavailable"}{" "}
        {provider.operations.login_check && details.detection === "installed" &&
          <button type="button" className="font-semibold text-gall" disabled={login.isPending}
            onClick={() => login.mutate()}>{login.isPending ? "Checking…" : "Check sign-in"}</button>}
        {status === "signed_out" && <p>Run <code>{provider.id === "codex_cli" ? "codex login" : "claude auth login"}</code> in a terminal.</p>}
        <br />
      </> : <>Key · {readable(details.credential)}<br /></>}
      Model · {readable(details.model)} {details.tested_model} · Last request · {readable(details.request)}
    </div>
  );
}
