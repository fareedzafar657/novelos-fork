import { api } from "@/lib/api";

export const purposes = {
  candidate: "Library candidate",
  research: "Book research",
  reading: "Private reading",
  voice: "Voice sample",
};
export type Purpose = keyof typeof purposes;
export type Source = {
  destination: Purpose; family: string; title: string; edition: string; revision: string; locator: string;
  creator: string; language: string; url: string; previous: string;
  storage: string; path: string; filename: string; rights: string[];
};
export type Result = {
  format: string; warnings?: string[]; units: {
    locator: string; title?: string; text?: string; thumbnail?: string; ocr?: boolean;
    cells?: { address: string; value: string; format: string }[];
  }[];
};
export type Receipt = Source & { ready?: boolean; id: string; scope: string; created_at: string };
type Preview = { duplicates: string[]; confirmation: string };
export const sources = {
  list: (root: string) => api.get<Receipt[]>(root),
  preview: async (root: string, data: Source, file?: File) => {
    let digest = "";
    if (data.storage === "managed") {
      if (!file || !file.size || file.size > 25 * 1024 * 1024) throw new Error("Select a file up to 25 MB.");
      const bytes = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
      digest = Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2, "0")).join("");
    }
    const metadata = { ...data, digest };
    const result = await api.post<Preview>(root + "/preview", metadata);
    return { ...result, metadata, file };
  },
  register: (root: string, reviewed: Preview & { metadata: Source; file?: File }) => {
    const body = new FormData();
    body.set("metadata", JSON.stringify(reviewed.metadata));
    body.set("confirmation", reviewed.confirmation);
    if (reviewed.file) body.set("file", reviewed.file);
    return api.post<Receipt>(root + "/register", body);
  },
  extract: (root: string, row: Receipt) =>
    api.post<Result>(root + "/" + row.id + "/extract", { fetch: row.storage === "wiki" && !row.ready }),
  remove: (root: string, id: string) => api.post(root + "/" + id + "/remove", {}),
  check: (root: string, id: string, path: string) =>
    api.post<{ status: string }>(root + "/" + id + "/check", { path }),
};
