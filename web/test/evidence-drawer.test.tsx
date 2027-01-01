import { act, fireEvent, render, screen } from "@testing-library/react";
import { ApiError } from "@/lib/api";
import { EvidenceDrawer } from "@/components/research/evidence-drawer";
import { evidenceApi, type EvidencePack } from "@/lib/api/evidence";

vi.mock("@/lib/api/evidence", () => ({ evidenceApi: { ask: vi.fn(), generate: vi.fn() } }));

it("opens the selected source and discards a delayed generation on book switch", async () => {
  const step = { fact: "f", claim: "c2", receipt: "r", unit: "u", subject: "Gate",
    attribute: "material", value: "pine", locator: "Book 2 p. 9" };
  const pack: EvidencePack = {
    scope: "Author comparison", rules: [], gaps: [], findings: [], ambiguity: [],
    sufficiency: { decision: "supported", id: "f", reason: "Direct" },
    generation: { model: "fixture", confirmation: "bound" },
    cited_answer: { method: "record", answer: "pine", steps: [step] },
    cards: [{ id: "f", title: "Gate", view: "Canon", value: "pine", status: "verified", reason: "Archive",
      citations: [{ id: "c1", locator: "Book 1 p. 9", superseded: true },
        { id: "c2", locator: step.locator, selected: true, preview: "Pine gate" }] }],
  };
  let finish!: (value: EvidencePack) => void;
  vi.mocked(evidenceApi.ask).mockResolvedValueOnce(pack);
  vi.mocked(evidenceApi.generate).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
  const { rerender } = render(<EvidenceDrawer id="one" />);
  fireEvent.change(screen.getByLabelText("Evidence question"), { target: { value: "Gate material" } });
  fireEvent.click(screen.getByText("Check evidence"));
  fireEvent.click(await screen.findByRole("button", { name: step.locator }));
  expect(screen.getByText("Pine gate")).toBeVisible();
  expect(document.activeElement?.textContent).toBe(step.locator);
  fireEvent.click(screen.getByText("Generate with fixture"));
  expect(evidenceApi.generate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Generate with fixture"));
  expect(evidenceApi.generate).toHaveBeenCalledWith("one", expect.objectContaining({ query: "Gate material" }), "bound");
  rerender(<EvidenceDrawer id="two" />);
  await act(async () => finish(pack));
  expect(screen.queryByText("Answer · pine")).toBeNull();
  confirm.mockRestore();
});

it("rechecks the current records after rejecting a draft without another generation", async () => {
  const pack: EvidencePack = {
    scope: "Author comparison", rules: [], gaps: [], findings: [], ambiguity: [], cards: [],
    cited_answer: { method: "record", answer: "original", steps: [] },
    generation: { model: "tiny", confirmation: "bound" },
    sufficiency: { decision: "supported", id: "a", reason: "Originally available" },
  };
  vi.mocked(evidenceApi.ask).mockResolvedValueOnce(pack).mockResolvedValueOnce({
    ...pack, generation: undefined, cited_answer: undefined, sufficiency: { decision: "abstain", reason: "Source removed" },
  });
  vi.mocked(evidenceApi.generate).mockClear().mockRejectedValueOnce(new ApiError(422, "unsafe draft"));
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(true);
  render(<EvidenceDrawer id="check" />);
  fireEvent.change(screen.getByLabelText("Evidence question"), { target: { value: "Gate pilot" } });
  fireEvent.click(screen.getByText("Check evidence"));
  fireEvent.click(await screen.findByText("Generate with tiny"));
  expect(await screen.findByText(/Model draft withheld/)).toBeVisible();
  expect(screen.getByText(/Source removed/)).toBeVisible();
  expect(screen.queryByText(/unsafe draft|Generate with tiny/)).toBeNull();
  expect(evidenceApi.generate).toHaveBeenCalledTimes(1);
  confirm.mockRestore();
});

it("shows the answer and numbers only the cited canon steps", async () => {
  const card = { title: "Archive", status: "verified", value: "Harbor", reason: "Guide",
    citations: [{ locator: "Sheet 2", selected: true }] };
  vi.mocked(evidenceApi.ask).mockResolvedValueOnce({
    scope: "Author comparison", rules: [], gaps: [], findings: [], ambiguity: [],
    sufficiency: { decision: "supported", id: "b", path: ["a", "b"], answer: "Harbor", reason: "Cited" },
    cards: [{ ...card, view: "Canon", id: "a" }, { ...card, view: "Canon", id: "b" },
      { ...card, view: "Canon", id: "unrelated" }],
  });
  render(<EvidenceDrawer id="demo" />);
  const input = screen.getByLabelText("Evidence question");
  fireEvent.change(input, { target: { value: "Ship's captain's home" } });
  fireEvent.click(screen.getByText("Check evidence"));
  expect(await screen.findByText("Answer · Harbor")).toBeVisible();
  expect(screen.getByText("Step 1 of 2")).toBeVisible();
  expect(screen.getByText("Step 2 of 2")).toBeVisible();
  expect(screen.getAllByText(/^Step /)).toHaveLength(2);
  fireEvent.change(input, { target: { value: "Other" } });
  expect(screen.queryByText("Answer · Harbor")).toBeNull();
});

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
