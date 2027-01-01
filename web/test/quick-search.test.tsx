import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { IndexStatus } from "@/components/settings/index-status";
import { retrieval } from "@/lib/api/retrieval";

vi.mock("@/lib/api", () => ({
  api: {}, qk: { projects: ["projects"] },
  projectsApi: { list: async () => [{ id: "demo", title: "Demo" }] },
}));

it("labels a limited memory search and lets the author request full hybrid scoring", async () => {
  const list = vi.spyOn(retrieval, "list").mockResolvedValue([]);
  const response = {
    hits: [], fallback: true, ambiguity: [], coverage: { memory: "scan interrupted" },
    sufficiency: { decision: "abstain" as const, reason: "No support" },
  };
  let finish!: () => void;
  const search = vi.spyOn(retrieval, "search").mockResolvedValue(response)
    .mockResolvedValueOnce({ ...response, fallback: false, coverage: {} })
    .mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(response); }));
  render(<QueryClientProvider client={new QueryClient()}><IndexStatus /></QueryClientProvider>);
  fireEvent.click(screen.getByText("Search and embedding indexes"));
  await screen.findByText("Demo");
  fireEvent.change(screen.getByLabelText("Search book"), { target: { value: "demo" } });
  fireEvent.change(screen.getByLabelText("Search question"), { target: { value: "Lantern" } });
  fireEvent.change(screen.getByLabelText("Method"), { target: { value: "quick" } });
  fireEvent.click(screen.getByText("Run search"));
  expect(await screen.findByText(/Keyword preview/)).toBeVisible();
  expect(search).toHaveBeenNthCalledWith(1, "demo", expect.objectContaining({ mode: "lexical" }));
  finish();
  expect(await screen.findByText(/Memory vector scan interrupted/)).toBeVisible();
  expect(search).toHaveBeenCalledWith("demo", expect.objectContaining({ quick: true, mode: "hybrid" }));
  fireEvent.change(screen.getByLabelText("Method"), { target: { value: "hybrid" } });
  fireEvent.click(screen.getByText("Run search"));
  await waitFor(() => expect(search).toHaveBeenCalledTimes(3));
  expect(search).toHaveBeenLastCalledWith("demo", expect.objectContaining({
    mode: "hybrid", query: "Lantern", kind: "all", chapter: null,
  }));
  expect(search.mock.calls.at(-1)?.[1]).not.toHaveProperty("quick");
  search.mockRestore();
  list.mockRestore();
});
