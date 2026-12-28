import { act, fireEvent, render, screen } from "@testing-library/react";
import { EvidenceDrawer } from "@/components/research/evidence-drawer";
import { evidenceApi, type EvidencePack } from "@/lib/api/evidence";

vi.mock("@/lib/api/evidence", () => ({ evidenceApi: { ask: vi.fn() } }));

it("discards late evidence after a scope change and clears visible results on edits", async () => {
  let finish!: (pack: EvidencePack) => void;
  const old = new Promise<EvidencePack>(resolve => { finish = resolve; });
  const pack: EvidencePack = {
    sufficiency: { decision: "supported", id: "1", reason: "Direct support" },
    scope: "Author comparison", rules: [], gaps: [], findings: [], ambiguity: [],
    cards: [{ id: "1", view: "Canon", title: "Route", status: "verified", value: "Future detail",
      reason: "Guide", citations: [{ locator: "Guide p. 2", selected: true },
        { locator: "Guide p. 1", superseded: true }] }],
  };
  vi.mocked(evidenceApi.ask).mockReturnValueOnce(old).mockResolvedValueOnce({ ...pack, cards: [],
    sufficiency: { decision: "abstain", reason: "Insufficient support" }, gaps: ["Withheld"] }).mockResolvedValueOnce(pack);
  render(<EvidenceDrawer id="demo" />);
  const input = screen.getByLabelText("Evidence question");
  fireEvent.change(input, { target: { value: "Route" } });
  const submit = () => fireEvent.click(screen.getByText("Check evidence"));
  submit();
  fireEvent.click(screen.getByText("Story scope and display"));
  const chapter = screen.getByLabelText("Chapter cutoff");
  fireEvent.change(chapter, { target: { value: "1" } });
  submit();
  expect(await screen.findByText("Withheld")).toBeVisible();
  expect(screen.getByText("Insufficient support")).toBeVisible();
  await act(async () => { finish(pack); await old; });
  expect(screen.queryByText("Future detail")).toBeNull();
  fireEvent.change(chapter, { target: { value: "" } });
  submit();
  expect(await screen.findByText("Future detail")).toBeVisible();
  expect(screen.getByText("Supporting fact")).toBeVisible();
  expect(screen.getByText(/verified source claim/)).toBeVisible();
  fireEvent.click(screen.getByText("Guide p. 1"));
  expect(screen.getByText(/Earlier account superseded/)).toBeVisible();
  fireEvent.change(input, { target: { value: "Other" } });
  expect(screen.queryByText("Future detail")).toBeNull();
});
