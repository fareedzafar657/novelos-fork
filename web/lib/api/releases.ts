import { api } from "@/lib/api";
import type { Detail } from "./universes";

type Decision = { action: string; method?: string; reason: string; at: string };
export type Claim = {
  id: string; fact: string; subject: string; attribute: string; value: string; domain: string;
  basis: string; quality: number; direct: boolean; title: string; edition: string; revision: string;
  position: string; family: string; origin: string; unseen: string; replaces: string; copied_from: string;
  language: string; translation?: string; decisions: Decision[]; aliases: string[];
};
export type Rule = { domain: string; family: string; rank: number; automatic: number | null };
type Fact = {
  fact: string; subject: string; domain: string; attribute: string; accounts: Claim[]; support: number;
  value: string | null; status: string; conflict: boolean; reason: string; selected?: string;
  override?: { reason: string; value: string };
};
export type Facts = Record<string, Fact>;
type Review = {
  confirmation: string; base: string; claims: Claim[]; changes: string[]; before: Facts; after: Facts;
  dirty: boolean; policy: { rules: Rule[]; revision: number; history: Decision[] };
};
type Impact = {
  confirmation: string; current: string; latest: string; number: number; target: number; compatible: boolean;
  facts: Facts; proposed: Facts; changes: string[]; mode: string;
  preferences: { rules?: Rule[]; history?: Decision[]; selective?: Record<string, string>; deferred?: string };
};
const root = (id: string) => "/universes/" + id + "/evidence";
const book = (id: string) => "/projects/" + id + "/evidence";
export const evidence = {
  inbox: (id: string) => api.get<Review>(root(id)),
  view: (key: string) => api.get<{ facts: Facts; unavailable: number; manifest: {
    predecessor?: string; published?: string; policy: number; reason?: string;
  } }>("/universes/releases/" + key + "/evidence"),
  submit: (id: string, body: unknown) => api.post<Claim>(root(id) + "/claims", body),
  policy: (id: string, body: unknown) => api.put(root(id) + "/policy", body),
  decide: (id: string, body: unknown) => api.post(root(id) + "/decide", body),
  publish: (id: string, body: unknown) => api.post<Detail>(root(id) + "/publish", body),
  impact: (id: string) => api.get<Impact>(book(id)),
  apply: (id: string, body: unknown) => api.put<Impact>(book(id), body),
};
