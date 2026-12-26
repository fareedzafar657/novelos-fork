import { api } from "@/lib/api";

export type Work = { id: string; title: string; edition: string; revision: string };
export type ReadingNote = {
  id: string; chapter: number; locator: string; tags: string[]; kind: string; text: string; proposal?: string;
};
export type Shelf = {
  revision: number; cutoff: number; analysis: boolean; transfer: boolean; notes: ReadingNote[];
  summary?: { counts: Record<string, number>; chapters: number[]; tags: [string, number][] };
};
export type Idea = { content: string; branch: string; time: number };
export type Preview = { confirmation: string; book: string; idea: Idea };
export const readingRoot = (pid: string) => `/sources/book/${pid}/reading`;

// No note, search term or proposed wording in URLs or query keys.
export const reading = {
  list: (pid: string) => api.get<Work[]>(readingRoot(pid)),
  request: (path: string, action: string, revision: number, fields: object = {}) =>
    api.post<Shelf>(path, { action, revision, ...fields }),
  preview: (path: string, revision: number, id: string, idea: Idea) =>
    api.post<Preview>(path, { action: "preview", revision, id, idea }),
};
