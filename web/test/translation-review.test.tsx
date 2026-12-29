import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { Pair } from "@/components/research/translation-compare";
import { languages, type Comparison } from "@/lib/api/languages";

it("keeps a machine draft separate and requires confirmation for a correction", async () => {
  const entry: Comparison = {
    id: "draft", created_at: new Date().toISOString(), original: "北門", origin: { title: "Guide" },
    source: "ja", target: "en", alternative: "South gate", warnings: ["Direction changed"], stale: false,
    provider: "ollama", model: "fixture", speaker: "", listener: "", note: "",
    adjustments: ["直 → Nao"], machine_output: "Raw model text",
  };
  const review = vi.spyOn(languages, "review").mockResolvedValue({});
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
  const refresh = vi.fn();
  const client = new QueryClient();
  const show = (value: Comparison) => <QueryClientProvider client={client}>
    <Pair entry={value} url="/language" refresh={refresh} />
  </QueryClientProvider>;
  const { rerender } = render(show(entry));
  fireEvent.click(screen.getByText(/Check automatic changes/));
  expect(screen.getByText("Raw model text")).toBeVisible();
  fireEvent.click(screen.getByText("Review and correct draft"));
  fireEvent.change(screen.getByLabelText(/explain why/), { target: { value: "Earlier explanation" } });
  fireEvent.change(screen.getByLabelText("Reviewed translation"), { target: { value: "North gate" } });
  expect(screen.getByLabelText(/explain why/)).toHaveValue("");
  fireEvent.click(screen.getByText("Save reviewed alternative"));
  expect(review).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Save reviewed alternative"));
  expect(await screen.findByText(/Saved separately/)).toBeVisible();
  expect(review).toHaveBeenCalledWith("/language", "draft", "North gate", "");
  expect(refresh).toHaveBeenCalledOnce();
  expect(screen.getByText("South gate")).toBeVisible();
  rerender(show({ ...entry, stale: true }));
  expect(screen.queryByText("Review and correct draft")).toBeNull();
  confirm.mockRestore();
  review.mockRestore();
});
