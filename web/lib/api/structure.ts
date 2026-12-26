import { api } from "@/lib/api";
import type { Detail } from "./universes";

export type Scalar = string | boolean | number;
export type Attribute = {
  key: string; name: string; description?: string; required?: boolean;
  kind: "text" | "number" | "boolean" | "reference";
  target?: string; minimum?: number; maximum?: number;
  formula?: { left: string; op: "+" | "-" | "*" | "/"; right: string };
  when?: { field: string; equals: Scalar };
};
export type Category = { key: string; name: string; description?: string; parent?: string; fields: Attribute[] };
export type Structure = { categories: Category[] };
export type Entry = {
  key: string; name: string; category: string; values: Record<string, Scalar>; evidence: Record<string, string>;
};
export type Mapping = { record: string; source: string; target: string };
export type Draft = { structure: Structure; records: Entry[]; mappings: Mapping[] };
export type Result = { key: string; name: string; active: Record<string, Scalar>; pending: string[]; inactive: string[] };
export type State = { draft: Draft; results: Result[] };
type Body = { draft: Draft } | { rollback_to: string };
export type Report = {
  truncated: boolean; results: Result[]; archived: string[]; changed_categories: string[]; affected: string[];
  records: Entry[]; structure: Structure; dependencies: Record<string, Attribute[]>;
  suggestions: { mapping: Mapping; evidence: string; value: Scalar }[];
  removed: { record: string; field: string; value: Scalar }[];
  confirmation: string; pins: { title: string; id: string; number: number }[];
};
export type Mapper = { id: string; name: string; book: string; project_id: string };
const path = (id: string) => "/universes/releases/" + id + "/structure";
export const structures = {
  inspect: (id: string) => api.get<State>(path(id)),
  agents: (id: string) => api.get<Mapper[]>(path(id) + "/agents"),
  suggest: (id: string, agent: Mapper, structure: Structure) =>
    api.post<Mapping[]>(path(id) + "/suggest", { structure, project_id: agent.project_id, agent_id: agent.id }),
  preview: (id: string, body: Body) => api.post<Report>(path(id) + "/preview", body),
  publish: (id: string, body: Body, confirmation: string) =>
    api.post<Detail>(path(id) + "/publish", { ...body, confirmation }),
};

export function fieldsFor(shape: Structure, key: string): Attribute[] {
  const visited = new Set<string>();
  const fields: Attribute[] = [];
  while (key && !visited.has(key)) {
    visited.add(key);
    const category = shape.categories.find(c => c.key === key);
    if (!category) break;
    fields.unshift(...category.fields);
    key = category.parent ?? "";
  }
  return fields;
}
