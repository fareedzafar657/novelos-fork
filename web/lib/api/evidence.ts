import { api } from "@/lib/api";

export type SelectionRef = { number: number; revision: number; start: number; quote: string };
export type Inquiry = { query: string; candidate?: string; anchor?: SelectionRef; chapter?: number; branch: string; perspective: string };
type Citation = {
  id?: string;
  selected?: boolean; superseded?: boolean;
  locator: string; preview?: string; value?: string; family?: string; basis?: string; rank?: number;
  quality?: number; origin?: string; copied_from?: string; direct?: boolean; box?: number[]; unseen?: string;
};
type Review = { action: "dismiss" | "exception" | "appeal" | "revoke"; scope: "passage" | "scene" | "chapter" | "book"; reason: string };
export type Issue = {
  id: string; confirmation: string; kind: string; severity: string; confidence: string; reason: string;
  suggestion: string; decision?: Review; history: Review[]; spans?: {chapter: number; quote: string}[];
};
export type Sufficiency =
  | { decision: "supported"; id: string; reason: string; path?: string[]; answer?: string }
  | { decision: "clarify" | "abstain"; reason: string };
export type EvidencePack = {
  snapshot?: string;
  generation?: { model: string; confirmation: string } | null;
  cited_answer?: {
    method: "record" | "model"; answer: string;
    steps: { fact: string; claim: string; subject: string; attribute: string; value: string;
      locator: string; receipt: string; unit: string }[];
  };
  sufficiency: Sufficiency;
  scope: string; ambiguity: string[]; gaps: string[]; rules: string[]; findings: Issue[];
  cards: {id: string; view: string; title: string; value: string; status: string; reason: string; citations: Citation[]}[];
};
export const evidenceApi = {
  status: (id: string, inquiry: Inquiry) =>
    api.post<{ snapshot: string }>(`/projects/${id}/evidence/context/status`, inquiry),
  generate: (id: string, inquiry: Inquiry, confirmation: string) =>
    api.post<EvidencePack>(`/projects/${id}/evidence/answer`, { inquiry, confirmation }),
  ask: (id: string, inquiry: Inquiry) => api.post<EvidencePack>(`/projects/${id}/evidence/context`, inquiry),
  review: (id: string, inquiry: Inquiry, issue: Issue, review: Review) =>
    api.post<EvidencePack>(`/projects/${id}/evidence/review`, {
      inquiry, finding: issue.id, confirmation: issue.confirmation, ...review,
    }),
};
