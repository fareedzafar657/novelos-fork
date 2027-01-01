import { expect, test } from "@playwright/test";
import { createBook } from "./helpers";

test("check inheritance and equipment separately before spending a resource", async ({ page, request }) => {
  const id = await createBook(request, "Practice checks");
  const url = `/api/projects/${id}/timeline`;
  const world = {
    events: [{ id: "try", label: "Trial", evidence: "Log", actor: "Rin", kind: "use", earliest: "0012-10-10T10:00" }],
    skills: [{ id: "ring", label: "Ring", evidence: "Rules", inheritance: "Lineage", equipment: "Bell", resource: "Focus", cost: 3 }],
    uses: [{ id: "attempt", label: "Attempt", evidence: "Log", event: "try", skill: "ring", available: 5 }],
  };
  expect((await request.post(url, { data: { world } })).ok()).toBeTruthy();
  await page.goto(`/p/${id}/timeline`);
  await page.getByRole("button", { name: /^uses$/i }).click();
  await page.locator("summary").filter({ hasText: "Attempt" }).click();
  await page.getByLabel(/^inheritance/i).selectOption("true");
  const equipment = page.getByLabel(/^equipment/i);
  await equipment.selectOption("false");
  await page.getByRole("button", { name: "Preview", exact: true }).click();
  await expect(page.getByText("impossible", { exact: true }).first()).toBeVisible();
  await equipment.selectOption("true");
  await page.getByRole("button", { name: "Save timeline" }).click();
  await expect(page.getByText(/Remaining · 2/)).toBeVisible();
  expect((await (await request.get(url)).json()).world.uses[0]).toMatchObject({ inheritance: true, equipment: true });
});

test("preview a delay, search by alias and save a separate timeline", async ({ page, request }) => {
  page.setDefaultTimeout(30_000);
  const id = await createBook(request, "World timing");
  await page.goto(`/p/${id}/timeline`);
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await button("Try a practice itinerary").click();
  await button("Save timeline").click();
  await expect(page.getByText("Age 11–12", { exact: true })).toBeVisible();
  await page.getByText("Depart Reed Post · leave", { exact: true }).click();
  await page.getByLabel(/earliest/i).filter({ visible: true }).fill("0012-10-09T08:00");
  await button("Preview").click();
  await expect(page.getByText("Age 12", { exact: true })).toBeVisible();
  await expect(page.getByText("impossible", { exact: true }).first()).toBeVisible();
  await page.getByLabel("Geography search").fill("East Arch");
  await button("Search").click();
  await expect(page.getByText("Reed Post", { exact: true })).toHaveCount(0);
  await expect(page.getByText("East Gate", { exact: true })).toBeVisible();
  await page.getByLabel("Alternative ID").fill("delayed");
  await button("Save as alternative").click();
  const variant = page.getByLabel("Timeline variant");
  await expect(variant).toHaveValue("delayed");
  await variant.selectOption("main");
  await expect(page.getByText("Age 11–12", { exact: true })).toBeVisible();
  await button("Show narrative order").click();
  await expect(button("Show chronological order")).toBeVisible();
});
