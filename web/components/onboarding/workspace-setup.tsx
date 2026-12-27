"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";

type Health = {
  configured: boolean; ready: boolean; message: string; queued: boolean; archives: string[];
  free_mb: number | null; same_volume: boolean | null;
};
type Report = {
  database: string; connected: boolean; revision?: string; head: string; vector: string | false;
  providers: string[]; cli: string[]; system: string; cores: number; memory_gib: number;
  docker_cli: boolean; psycopg: boolean; storage_mb: number; writable: boolean;
  books?: number; chapters?: number; latency_ms?: number; diagnostic?: string; backup: Health;
};
type Result = { status: "queued"; message: string } | {
  status: "verified"; books: number; chapters: number; versions: number; files: number; revision: string;
};
const modes = {
  Native: "Keep the app and command-line tools on this machine. Keep SQLite for existing books or install PostgreSQL 16 with pgvector separately.",
  Docker: "Run the web and API services with Compose. Keep data on persistent volumes and mount a separate backup folder. Host CLI sign-ins are not available inside the API container.",
  Hybrid: "Keep the app and signed-in tools on the host. Run a separate PostgreSQL container on loopback. Measure the disposable pgvector setup before choosing it. Its temporary volume must never hold real books.",
};
type Mode = keyof typeof modes;

export function WorkspaceSetup() {
  const [open, setOpen] = useState(false);
  // The browser can open native details before React attaches the toggle handler.
  return <details className="my-4 rounded-xl border border-rule bg-sheet p-4 text-sm text-body"
    suppressHydrationWarning ref={node => { if (node?.open) setOpen(true); }}
    onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-semibold text-ink">Workspace setup and backup checks</summary>
    {open && <Walkthrough />}
  </details>;
}

function Walkthrough() {
  const [step, setStep] = useState(1);
  const [mode, setMode] = useState<Mode>("Native");
  const check = useQuery({ queryKey: ["workspace-setup"], queryFn: () => api.get<Report>("/setup"),
    retry: false, gcTime: 0, refetchOnWindowFocus: false });
  const d = check.data;
  return <div className="mt-4 space-y-4">
    <p>These checks only inspect the running server. Choosing a guide leaves your installation, model permissions and data unchanged.</p>
    <div className="flex flex-wrap gap-2">
      {["Installation", "Database", "Backup"].map((title, i) =>
        <Button size="sm" key={title} aria-pressed={step === i + 1} variant={step === i + 1 ? "primary" : "secondary"}
          onClick={() => setStep(i + 1)}>{i + 1}. {title}</Button>)}
      <Button variant="ghost" size="sm" disabled={check.isFetching} onClick={() => void check.refetch()}>Check again</Button>
    </div>
    {check.isError && <p role="alert">Could not inspect the workspace. Check the server and database connection.</p>}
    {check.isPending && <p role="status">Checking this installation...</p>}
    {d && step === 1 && <>
      <p>{d.system} · {d.cores} logical processors · {d.memory_gib} GiB RAM · {d.storage_mb} MiB free on the data volume</p>
      <p>{d.cores <= 4 || d.memory_gib < 16 ? "Start with one worker and pause indexing while writing." :
        "Measure editor responsiveness before increasing background workers."}</p>
      <div className="flex flex-wrap gap-2">{(Object.keys(modes) as Mode[]).map(choice =>
        <Button key={choice} size="sm" variant={mode === choice ? "primary" : "secondary"}
          aria-pressed={mode === choice} onClick={() => setMode(choice)}>{choice}</Button>)}</div>
      <p>{modes[mode]}</p>
      {mode !== "Native" && <p>{d.docker_cli ? "Docker CLI found. Check engine readiness with docker version on the host." :
        "Docker CLI unavailable to this server. Check Docker Desktop or Engine on the host."}</p>}
      <p>CLI tools found · {d.cli.join(", ") || "None"}<br />Configured providers · {d.providers.join(", ") || "None"}</p>
      <p>Detection runs no model requests. Use Connections to review permissions, background work and spending limits.</p>
    </>}
    {d && step === 2 && <>
      <p>{d.database} · {d.connected ? "Connected" : "Offline"} · {d.books ?? "?"} books · {d.chapters ?? "?"} chapters</p>
      <p>Schema {d.revision ?? "unknown"} · Target {d.head} · {d.latency_ms ?? "?"} ms for a single query</p>
      <p>{d.writable ? "Data folder writable." : "Repair data folder permissions."} {d.storage_mb < 512 && "Free space before migration."}</p>
      <p>{d.psycopg ? "PostgreSQL driver installed." : "Install the postgres extra before connecting to PostgreSQL."} {d.vector ?
        "pgvector " + d.vector + " passed a filtered search." : "pgvector unverified. Ask the database administrator to enable vector in public on a disposable target."}</p>
      {d.diagnostic && <p role="alert">{d.diagnostic}</p>}
      <p>Back up first. Use a closed SQLite copy and matching media for migration preview. Review counts and resolve every blocker before changing the database URL. Starting the server can apply migrations.</p>
      <code className="block break-all rounded-lg bg-paper p-3">python -m server.services.migration_preview snapshot/novel_os.db --media snapshot/media</code>
      {mode === "Hybrid" && <p>Use compose.pgvector.yaml and the loopback rehearsal instructions in docs/database-rehearsal.md. Compare timings with native setup before deciding.</p>}
    </>}
    {d && <div hidden={step !== 3}><Backups health={d.backup} refresh={() => void check.refetch()} /></div>}
    {step < 3 && <Button size="sm" onClick={() => setStep(step + 1)}>Continue to {step === 1 ? "database" : "backup"}</Button>}
  </div>;
}

function Backups({ health, refresh }: { health: Health; refresh: () => void }) {
  const [choice, setChoice] = useState("");
  const selected = health.archives.includes(choice) ? choice : health.archives[0];
  const action = useMutation({
    mutationFn: (name?: string) => name ? api.post<Result>("/setup/preview", { name }) : api.post<Result>("/setup/backup"),
    onSettled: refresh, retry: false,
  });
  const result = action.data;
  return <div className="space-y-3">
    <p>Workspace rehearsals encrypt all books, local history and media up to 64 MiB. Cloud upload is off. Pause editing first. Portable book ZIPs and recycle bin recovery stay separate.</p>
    <p>{health.message} {health.free_mb !== null && health.free_mb + " MiB free."}</p>
    {health.same_volume !== null && <p>{health.same_volume ? "Same volume as workspace data. This cannot protect against drive loss." :
      "Different volume. Confirm the physical disk is independent."}</p>}
    {!health.ready && <p>Configure NOVEL_OS_BACKUP_DIR, its .novelos-target marker and NOVEL_OS_BACKUP_KEY on the server. Keep a separate key copy. See docs/RECOVERY.md.</p>}
    {health.queued && <p>A backup is pending. Retry after reconnecting to take a fresh snapshot.</p>}
    <Button size="sm" disabled={action.isPending || !health.configured}
      onClick={() => { setChoice(""); action.mutate(undefined); }}>{health.queued ? "Retry backup" : "Back up and verify"}</Button>
    {selected && <>
      <label className="block">Workspace archive (UTC)
        <select className="mt-1 block w-full rounded-lg border border-rule bg-paper p-2" disabled={action.isPending}
          value={selected} onChange={e => { action.reset(); setChoice(e.target.value); }}>
          {health.archives.map(name => <option key={name}>{name}</option>)}
        </select>
      </label>
      <Button size="sm" variant="secondary" disabled={action.isPending} onClick={() => action.mutate(selected)}>Preview restore</Button>
    </>}
    {action.isPending && <p role="status">Verifying in temporary storage...</p>}
    {action.isError && <p role="alert">{action.error.message}</p>}
    {result && <p role="status">{result.status === "queued" ? "Queued. " + result.message :
      "Verified in isolation. " + result.books + " books, " + result.chapters + " chapters, " + result.versions +
      " versions and " + result.files + " files. Schema " + result.revision + ". Working data unchanged."}</p>}
  </div>;
}
