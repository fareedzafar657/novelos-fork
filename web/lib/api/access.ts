import { api } from "@/lib/api";

export type Kind = "memory" | "chapter" | "message" | "codex";
export type Scene = { time: number; position: number; viewpoint: string };
export type Grant = { audiences: string[]; operations: string[]; known_from: number; reveal_at: number };
export type ReviewItem = { id: string; label: string; stamp: string; grant: Grant | null; changed: boolean };
export type Policy = {
  protected: true; revision: number; scenes: Record<string, Scene>;
  history: { id: string; created_at: string; operation: string; recipient: string; resources: string[] }[];
};
const base = (id: string) => `/projects/${id}/access`;
export const accessApi = {
  settings: (id: string) => api.get<Policy | { protected: false }>(base(id)),
  protect: (id: string) => api.post(base(id) + "/protect"),
  records: (id: string, kind: Kind, offset: number) =>
    api.get<{ items: ReviewItem[]; revision: number; more: boolean }>(`${base(id)}/records/${kind}?offset=${offset}`),
  content: (id: string, kind: Kind, rid: string) =>
    api.get<{ text: string; stamp: string }>(`${base(id)}/records/${kind}/${rid}`),
  review: (id: string, revision: number, kind: Kind, item: ReviewItem, grant: Grant | null) =>
    api.put(`${base(id)}/records/${kind}/${item.id}`, { revision, stamp: item.stamp, grant }),
  scene: (id: string, revision: number, cid: string, scene: Scene) =>
    api.put(`${base(id)}/scenes/${cid}`, { revision, scene }),
  status: (id: string, revision: number, agent_id: string, chapter: number, task: string, thread_id?: string) =>
    api.post<{ snapshot: string }>(base(id) + "/preview/status",
      { revision, agent_id, chapter, task, thread_id }),
  preview: (id: string, revision: number, agent_id: string, chapter: number, task: string, thread_id?: string) =>
    api.post<{ system: string; user: string; revision: number; snapshot: string }>(base(id) + "/preview",
      { revision, agent_id, chapter, task, thread_id }),
};
