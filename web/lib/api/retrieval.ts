import { api } from "@/lib/api";

import type { Sufficiency } from "./evidence";

export type Profile = {
  kind: "memory" | "library"; provider: "ollama" | "openai"; model: string; dimension: number;
  languages: string; version: string;
};
type Generation = {
  id: string; status: string; profile: Profile; total: number; done: number; reused: number;
  eta: number | null; reason: string; created: string;
};
type Result = {
  sufficiency: Sufficiency;
  hits: { id: string; kind: string; status: string; text: string; locator: string; ranks: Record<string, number> }[];
  fallback: boolean; ambiguity: string[]; coverage: Record<string, string>;
};
const root = (pid: string) => "/projects/" + pid + "/retrieval";
export const retrieval = {
  list: (pid: string) => api.get<Generation[]>(root(pid) + "/indexes"),
  build: (pid: string, profile: Profile) => api.post<Generation>(root(pid) + "/indexes", profile),
  change: (pid: string, key: string, action: string) =>
    api.post<Generation>(root(pid) + "/indexes/" + key, { action }),
  search: (pid: string, body: unknown) => api.post<Result>(root(pid) + "/search", body),
};
