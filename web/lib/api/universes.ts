import { api } from "@/lib/api";

export type Template = {
  format_version: number;
  structure?: import("./structure").Structure;
  name: string;
  description: string;
  aliases: { alias: string; target: string }[];
};
export type Release = { id: string; universe_id: string; number: number; name: string };
export type Detail = Omit<Release, "name"> & { config: Template };
export type Preview = {
  project_id: string; title: string; before: string; after: string; release_id: string | null;
  chapters: number; entries: number; confirmation: string;
};

const url = "/universes";
const link = (id: string) => "/projects/" + id + "/universe";
export const universes = {
  list: () => api.get<Release[]>(url),
  get: (id: string) => api.get<Detail>(url + "/releases/" + id),
  validate: (body: unknown) => api.post<Template>(url + "/validate", body),
  save: (config: Template, base?: Detail) => base
    ? api.post<Detail>(url + "/" + base.universe_id + "/releases", { config, base_release_id: base.id })
    : api.post<Detail>(url, config),
  preview: (id: string, release_id: string | null) => api.post<Preview>(link(id) + "/preview", { release_id }),
  apply: ({ project_id, release_id, confirmation }: Preview) =>
    api.put<Preview>(link(project_id), { release_id, confirmation }),
  resolve: (id: string, alias: string) =>
    api.post<{ target: string | null; release_id: string }>(link(id) + "/resolve", { alias }),
};
