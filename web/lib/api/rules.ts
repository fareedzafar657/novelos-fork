import { api } from "@/lib/api";
import type { Entry, Mapper, Scalar } from "./structure";
import type { Detail } from "./universes";

export type Predicate = { field: string; op: "eq" | "ne" | "lt" | "le" | "gt" | "ge"; value: Scalar; reason?: string };
export type Rule = {
  key: string; title: string; description: string; category: string;
  kind: "strict" | "tendency" | "speculation"; severity: "error" | "warning" | "info";
  action: "require" | "forbid"; when: Predicate[]; alternatives: Predicate[]; exceptions: Predicate[];
};
export type Decision = {
  rule: string; record: string; name: string; status: string; severity: string; reason: string; missing: string[];
};
export type Evaluation = {
  decisions: Decision[];
  conflicts: { left: string; right: string; blocking: boolean }[];
};
export type Review = Evaluation & { release_id: string; rules: Rule[] };
export type Preview = Evaluation & { confirmation: string };
export type Draft = { rules: Rule[]; scenario: Entry | null };
const path = (id: string) => "/universes/releases/" + id + "/rules";
export const ruleApi = {
  review: (id: string, scenario: Entry | null = null) => api.post<Review>(path(id) + "/review", { scenario }),
  pinned: (id: string) => api.post<Review>("/projects/" + id + "/continuity/rules", {}),
  preview: (id: string, body: Draft) => api.post<Preview>(path(id) + "/preview", body),
  publish: (id: string, body: Draft, confirmation: string) =>
    api.post<Detail>(path(id) + "/publish", { ...body, confirmation }),
  suggest: (id: string, agent: Mapper, description: string) =>
    api.post<Rule>(path(id) + "/suggest", { project_id: agent.project_id, agent_id: agent.id, description }),
};
