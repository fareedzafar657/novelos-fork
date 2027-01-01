import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { UsagePanel } from "@/components/settings/usage-panel";
import { api } from "@/lib/api";
import type { ProviderInfo } from "@/lib/api/settings";

vi.mock("@/lib/api", () => ({
  api: { get: vi.fn(), put: vi.fn() }, projectsApi: { list: async () => [{ id: "book", title: "Glass" }] },
}));

it("keeps grants off, separates books, warns on spend and shows unknown cost", async () => {
  const user = userEvent.setup();
  const policy = { revision: 2, override: "", grants: [], limits: [{ period: "day", amount: 1000000 }] };
  vi.mocked(api.get).mockResolvedValue({ policy, spent: [850000], history: [{
    id: "row", created_at: "2026-11-01T00:00:00", status: "completed",
    detail: { provider: "codex_cli", cost: null, estimate: null, held: 0, billing: "subscription" },
  }] });
  const qc = new QueryClient();
  render(<QueryClientProvider client={qc}>
    <UsagePanel providers={[{ id: "codex_cli", operations: { text: true } } as ProviderInfo]} />
  </QueryClientProvider>);
  await user.click(screen.getByText("Permissions and spending"));
  expect(await screen.findByText("No operations approved.")).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("80%");
  expect(screen.getByText(/Cost Unknown/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("Workspace"), "book");
  await user.selectOptions(await screen.findByLabelText("Provider"), "codex_cli");
  await user.selectOptions(screen.getByLabelText("Billing"), "subscription");
  expect(screen.getByLabelText("Allow manuscript content")).not.toBeChecked();
  expect(screen.getByLabelText("Allow source material")).not.toBeChecked();
  await user.click(screen.getByLabelText("Approve background only"));
  expect(api.put).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Approve operation" }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith("/settings/usage/book", expect.objectContaining({
    revision: 2, grants: [expect.objectContaining({ provider: "codex_cli", operation: "text", background: true,
      manuscript: false, source: false, billing: "subscription" })],
  })));
});
