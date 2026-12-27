import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { renderToString } from "react-dom/server";
import { SourceInbox } from "@/components/research/source-inbox";
import { ReviewControls } from "@/components/settings/review-controls";
import { UsagePanel } from "@/components/settings/usage-panel";
import { api } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  api: { get: vi.fn(() => new Promise(() => {})) },
  projectsApi: { list: async () => [{ id: "book", title: "Harbor" }] },
  qk: { projects: ["projects"] },
}));
vi.mock("@/lib/api/universes", () => ({ universes: { list: async () => [] } }));

function serverPage(child: ReactNode) {
  const client = new QueryClient();
  const ui = <QueryClientProvider client={client}>{child}</QueryClientProvider>;
  const container = document.body.appendChild(document.createElement("div"));
  container.innerHTML = renderToString(ui);
  return {
    page: within(container),
    hydrate: () => render(ui, { container, hydrate: true }),
  };
}

it("adopts a native permissions expansion that finished before hydration", async () => {
  const user = userEvent.setup();
  const { page, hydrate } = serverPage(<UsagePanel providers={[]} />);
  const summary = page.getByText("Permissions and spending");
  await user.click(summary);
  expect(summary.parentElement).toHaveAttribute("open");
  hydrate();
  expect(page.getByLabelText("Workspace")).toHaveValue("studio");
  await user.click(summary);
  expect(page.queryByLabelText("Workspace")).toBeNull();
});

it("keeps the first available source choice and clears the destination on a change", async () => {
  const user = userEvent.setup();
  const { page, hydrate } = serverPage(<SourceInbox />);
  const purpose = page.getByLabelText("Intended use");
  expect(purpose).toBeDisabled();
  hydrate();
  expect(purpose).toBeEnabled();
  await user.selectOptions(purpose, "reading");
  expect(purpose).toHaveValue("reading");
  expect(await page.findByRole("option", { name: "Harbor" })).toBeInTheDocument();
  await user.selectOptions(page.getByLabelText("Writing project"), "book");
  await user.selectOptions(purpose, "research");
  expect(page.getByLabelText("Writing project")).toHaveValue("");
});

it("opens the current book on the first enabled keyboard activation", async () => {
  const user = userEvent.setup();
  const { page, hydrate } = serverPage(<ReviewControls id="harbor" />);
  const button = page.getByRole("button");
  expect(button).toBeDisabled();
  hydrate();
  expect(button).toHaveAccessibleName("Manuscript review");
  button.focus();
  await user.keyboard("{Enter}");
  expect(button).toHaveAttribute("aria-expanded", "true");
  expect(api.get).toHaveBeenCalledWith("/projects/harbor/manuscript-review");
});
