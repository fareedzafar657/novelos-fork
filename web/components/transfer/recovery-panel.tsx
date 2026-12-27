"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { useToast } from "@/components/ui/toast";
import { api, projectsApi, qk, type Project } from "@/lib/api";

const categories = {
  project: "Books", chapter: "Chapters", scene: "Removed scenes", media: "Images",
  snapshots: "Automatic snapshots", logs: "Processing logs",
};
type Policy = Record<keyof typeof categories, number>;
type Item = {
  id: string; project_id: string; title: string; kind: "project" | "chapter" | "scene" | "media";
  expires: string; expired: boolean; available: boolean; versions: number; scenes: number;
};
type Review = Item & {
  book: string; exports: string[]; dependencies: Record<string, number>; shared: number; confirmation: string;
  chapter_id: string | null; choices: { index: number; sample: string }[];
};
type Cleanup = { snapshots: number; logs: number; confirmation: string };
const field = "block w-full rounded-lg border border-rule bg-paper p-2 text-sm text-ink";
const url = "/recovery";

function draftNotice(item: Review) {
  const prefix = "novelos:draft:v1:" + item.project_id + ":" + (item.chapter_id ? item.chapter_id + ":" : "");
  try {
    const count = Object.keys(localStorage).filter(key => key.startsWith(prefix)).length;
    return count ? count + " local editing drafts may remain in this browser. Review them before deleting." : "";
  } catch {
    return "Browser draft storage is unavailable.";
  }
}

export function RecoveryPanel({ projects }: { projects: Project[] }) {
  const [open, setOpen] = useState(false);
  // Honor a click on the server-rendered summary before the toggle handler attached.
  return <details className="my-5 rounded-xl border border-rule bg-sheet p-4 text-sm text-body"
    suppressHydrationWarning ref={node => { if (node?.open) setOpen(true); }}
    onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer font-semibold text-ink">Recycle bin and retention</summary>
    {open && <Bin projects={projects} />}
  </details>;
}

function Bin({ projects }: { projects: Project[] }) {
  const qc = useQueryClient();
  const toast = useToast();
  const { confirm, dialog } = useConfirm();
  const [id, setId] = useState("");
  const [book, setBook] = useState("");
  const list = useQuery({ queryKey: [url], queryFn: () => api.get<{ items: Item[]; policy: Policy }>(url), gcTime: 0 });
  const preview = useQuery({ queryKey: [url, id], queryFn: () => api.get<Review>(url + "/" + id),
    enabled: !!id, gcTime: 0, retry: false });
  const action = useMutation({
    mutationFn: (run: () => Promise<unknown>) => run(),
    onSuccess: async () => {
      setId("");
      setBook("");
      await Promise.all([[url], qk.projects, ["p"]].map(queryKey => qc.invalidateQueries({ queryKey })));
      toast("Recovery settings and library updated", "success");
    },
    onError: (e: Error) => {
      toast(e.message, "error");
      void qc.invalidateQueries({ queryKey: [url] });
    },
  });
  const selected = projects.find(p => p.id === book);
  const item = preview.data;
  if (!list.data) return <p role="status">{list.isError ? "Could not load the recycle bin." : "Loading…"}</p>;
  const { policy, items } = list.data;
  const restore = (scene?: number) => action.mutate(() => api.post(url + "/" + id + "/restore", { scene }));
  const cleanup = async () => {
    try {
      const review = await api.get<Cleanup>(url + "/cleanup");
      if (await confirm({ title: "Remove expired records?", danger: true, confirmLabel: "Remove records",
        body: `Across this studio, ${review.snapshots} automatic snapshots and ${review.logs} processing logs will be permanently removed. Manual snapshots, conversations, active charges and downloaded backups stay in place.` })) {
        action.mutate(() => api.post(url + "/cleanup", review));
      }
    } catch (error) { toast(String(error), "error"); }
  };
  return <div className="mt-4 space-y-4">
    {dialog}
    <p>Restore a chapter at the end of its book or copy one scene into a new chapter. Review expired items before deleting them permanently.</p>
    <fieldset disabled={action.isPending} className="space-y-4">
      {items.length === 0 && <p className="text-muted">The recycle bin is empty.</p>}
      {items.map(row => <div key={row.id} className="border-t border-rule pt-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div><strong>{row.title}</strong> · {row.kind}
            <p className="text-xs">{projects.find(p => p.id === row.project_id)?.title} {row.expired ? "Expired" : "Expires"} {row.expires} UTC</p>
          </div>
          <Button size="sm" variant="secondary" onClick={() => setId(id === row.id ? "" : row.id)}>
            {id === row.id ? "Close review" : "Review"}
          </Button>
        </div>
        {id === row.id && preview.isError && <p role="alert">Item unavailable. Refresh the library.</p>}
        {id === row.id && item && <section className="mt-3 space-y-3 rounded-lg bg-paper p-4">
          <p>{item.book} · {item.versions} versions · {item.scenes} scenes · {item.shared} other file references</p>
          <p className="break-words text-xs">{Object.entries(item.dependencies).map(([k, v]) => k + " × " + v).join(" · ")}</p>
          <p>Recorded backup exports · {item.exports.length} {item.exports.join(", ")}. Downloaded copies and other devices can’t be verified or erased here.</p>
          {item.kind !== "media" && <p>{draftNotice(item)}</p>}
          {item.kind === "project" && <p>Restoring keeps reader links closed and resets access grants. Permanent deletion includes files and all recycled items for this book.</p>}
          {item.kind === "chapter" && <p>Conversations and recordings are kept separately. Review access again after restoring.</p>}
          {!!item.shared && <p>The shared file will be kept.</p>}
          {!item.available ? <p>Restore the book first.</p> : <>
            {!item.expired && <>
              {item.kind !== "scene" && <Button size="sm" onClick={() => restore()}>Restore {item.kind}</Button>}
              {item.choices.map(choice => <div key={choice.index} className="flex flex-wrap items-center gap-3">
                <Button size="sm" variant="secondary" onClick={() => restore(choice.index)}>Copy scene {choice.index + 1}</Button>
                <span className="break-words">{choice.sample}</span>
              </div>)}
            </>}
            <div><Button size="sm" variant="danger" onClick={async () => {
              if (await confirm({ title: "Permanently delete " + item.title + "?", danger: true,
                body: "This cannot be undone. Copies in downloaded backups and unsaved browser drafts may remain.",
                confirmLabel: "Delete permanently" })) {
                action.mutate(() => api.post(url + "/" + item.id + "/purge", { confirmation: item.confirmation }));
              }
            }}>Delete permanently</Button></div>
          </>}
        </section>}
      </div>)}
      <details className="border-t border-rule pt-3">
        <summary className="cursor-pointer font-medium">Retention periods and cleanup</summary>
        <form key={JSON.stringify(policy)} className="my-4 grid gap-3 sm:grid-cols-2" onSubmit={e => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          const days = Object.fromEntries(Object.keys(policy).map(key => [key, Number(form.get(key))]));
          action.mutate(() => api.put(url + "/policy", days));
        }}>
          <p className="sm:col-span-2">Days from creation or deletion, including existing records. Manual snapshots and conversations don’t expire automatically.</p>
          {Object.entries(categories).map(([key, title]) => <label key={key}>{title}
            <input type="number" className={field} min={1} max={3650} required name={key}
              defaultValue={policy[key as keyof Policy]} />
          </label>)}
          <Button size="sm" type="submit">Save periods</Button>
          <Button size="sm" variant="secondary" type="button" onClick={cleanup}>Review expired snapshots and logs</Button>
        </form>
      </details>
      {!!projects.length && <details className="border-t border-rule pt-3">
        <summary className="cursor-pointer font-medium">Move a book to the recycle bin</summary>
        <label className="my-3 block">Book<select className={field} value={book} onChange={e => setBook(e.target.value)}>
          <option value="">Choose a book</option>
          {projects.map(p => <option key={p.id} value={p.id}>{p.title}</option>)}
        </select></label>
        {selected && <Button size="sm" variant="danger" onClick={async () => {
          if (await confirm({ title: "Recycle " + selected.title + "?", danger: true, confirmLabel: "Recycle book",
            body: `The book, its ${selected.chapter_count} chapters and its files will be recoverable for ${policy.project} days. Reader links and processing approvals will be withdrawn.` })) {
            action.mutate(() => projectsApi.remove(selected.id));
          }
        }}>Recycle book</Button>}
      </details>}
    </fieldset>
  </div>;
}
