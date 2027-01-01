import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PanelReview } from "@/components/research/panel-review";
import { api } from "@/lib/api";
import type { Receipt } from "@/lib/api/sources";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), post: vi.fn() } }));

it("finds a pending reading locally and reopens its exact region", async () => {
  const user = userEvent.setup();
  const item = {
    id: 1, page: 1, order: 1, box: [500, 0, 1000, 1000], script: "eng", rtl: true,
    previous: 0, engine: "manual", threshold: 80, lines: [], current: true,
    status: "pending", unresolved: true,
    reading: { text: "Hold!", speakers: "Ren?", translation: "Wait", confidence: 95,
      observations: "Shield", inference: "", continuity: "" },
  };
  vi.mocked(api.get).mockResolvedValue({
    revision: 2, image: "AAAA", local: [], routes: [], panels: [item.box],
    items: [item, { ...item, id: 2, order: 2, box: [0, 0, 500, 1000],
      reading: { ...item.reading, text: "Stop", speakers: "Mio" } }],
  });
  render(<QueryClientProvider client={new QueryClient()}>
    <PanelReview root="/test" row={{ id: "demo", language: "en", family: "manga" } as Receipt}
      page={1} navigate={vi.fn()} />
  </QueryClientProvider>);
  await user.click(screen.getByText("Review panels"));
  const input = await screen.findByLabelText("Search reading history");
  await user.type(input, "ren");
  await user.click(screen.getByText("Reopen region"));
  expect(screen.getByLabelText("Transcription")).toHaveValue("Hold!");
  expect(screen.getByLabelText(/Keep pending/)).toBeChecked();
  await user.clear(input);
  await user.click(screen.getByLabelText(/Only this region/));
  expect(screen.getAllByText("Reopen region")).toHaveLength(1);
  expect(screen.getByText(/Region 500, 0, 1000, 1000/)).toBeVisible();
  expect(api.post).not.toHaveBeenCalled();
});
