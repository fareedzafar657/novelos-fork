import { api } from "@/lib/api";

export type Term = {
  kind: string; original: string; preferred: string; romanization: string; aliases: string[];
  speaker: string; listener: string; note: string;
};
export type Profile = {
  revision: number; source: string; research: string; manuscript: string; prose: boolean; terms: Term[];
};
export type Route = {
  provider: string; model: string; source: boolean; manuscript: boolean; billing: string;
  fixed: number; input_rate: number; output_rate: number;
};
export type Workspace = { profile: Profile; routes: Route[]; aliases: { alias: string; target: string }[] };
export type Unit = { unit: string; locator: string; text: string; status?: string; translation?: string };
type Origin = {
  receipt?: string;
  title: string; revision?: string | number; edition?: string; locator?: string; position?: string;
  unit?: string; creator?: string; language?: string; box?: number[]; review?: string; start?: number;
};
export type Comparison = {
  machine_output?: string; adjustments?: string[];
  id: string; created_at: string; original: string; origin: Origin; reference?: Origin;
  source: string; target: string; alternative: string; warnings: string[]; stale: boolean;
  provider: string; model: string; note: string; speaker: string; listener: string;
};
export type Hit = { match: string; ambiguous: boolean; choices: Term[] };
export const languages = {
  get: (url: string) => api.get<Workspace>(url),
  save: (url: string, config: Profile) => api.put<Profile>(url, config),
  lookup: (url: string, text: string, speaker: string, listener: string) =>
    api.post<Hit[]>(url + "/lookup", { text, speaker, listener }),
  units: (url: string, key: string) => api.get<Unit[]>(url + "/units/" + key),
  compare: (url: string, body: unknown) => api.post(url + "/compare", body),
  history: (url: string, offset: number) => api.get<Comparison[]>(url + "/history?offset=" + offset),
  review: (url: string, id: string, alternative: string, reason = "") =>
    api.post(url + "/history/" + id + "/review", { alternative, reason, confirmed: true }),
  remove: (url: string, key: string) => api.del(url + "/history/" + key),
};
