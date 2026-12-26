import { api } from "@/lib/api";

type Support = {
  context?: boolean; chapter?: string; number?: number; revision?: number; scene?: number; quote?: string; start?: number;
  end?: number; research?: string; fact?: string; claim?: string;
};
export type Assertion = {
  id: string; origin: string; source: string; category: string; conclusion: string; perspective: string; time: number;
  branch: string; content: string; decision: string; confidence: number; explanation: string; state: string;
  supported: boolean; matches: number[]; fallback?: string; checks: boolean[]; refs: Support[]; depends: string[];
  history: { action: string; reason: string; at: string; content: string; conclusion: string }[];
};
export type Story = {
  items: Assertion[]; queue: string[]; confirmation: string;
  chapters: { id: string; title: string; number: number; revision: number }[];
  sources: { research?: string; fact?: string; claim?: string; source: string; label: string; excerpt: string;
    status?: string; confidence: number }[];
  settings: { watch: string[]; automatic: string[]; fallback: string };
};
const path = (pid: string) => "/projects/" + pid + "/story";
export const story = {
  get: (pid: string) => api.get<Story>(path(pid)),
  save: (pid: string, body: unknown) => api.put<Story>(path(pid), body),
};
