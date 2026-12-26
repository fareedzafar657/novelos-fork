import { expect, test } from "@playwright/test";

test("author a requirement, test an exception and review the pinned decision", async ({ request, page }) => {
  const created = await request.post("/api/universes", { data: {
    format_version: 1, name: "Marina", structure: { categories: [{ key: "boat", name: "Boat", fields: [
      { key: "ready", name: "Ready", kind: "boolean" }, { key: "towed", name: "Towed", kind: "boolean" },
    ] }] },
  } });
  const { id } = await created.json();
  const structure = "/api/universes/releases/" + id + "/structure";
  const data = await (await request.get(structure)).json();
  data.draft.records.push({ key: "wren", name: "Wren", category: "boat", values: { ready: false, towed: false } });
  const { confirmation } = await (await request.post(structure + "/preview", { data: { draft: data.draft } })).json();
  expect((await request.post(structure + "/publish", { data: { draft: data.draft, confirmation } })).ok()).toBeTruthy();
  const book = await (await request.post("/api/projects", { data: { title: "Crossing" } })).json();
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await page.goto("/universes");
  await page.getByText("Rules and scenarios", { exact: true }).click();
  await button("Add rule").click();
  await page.getByLabel("Rule title").fill("Check before launch");
  await page.getByLabel("Field for alternative 1").selectOption("ready");
  await page.getByLabel("Value for alternative 1").selectOption("true");
  await button("Add exception").click();
  await page.getByLabel("Field for exception 1").selectOption("towed");
  await page.getByLabel("Value for exception 1").selectOption("true");
  await page.getByLabel("Exception reason").fill("Under tow");
  await page.getByLabel("Temporary scenario").selectOption("boat");
  await button("Preview rules").click();
  await expect(page.getByText("unresolved / info")).toBeVisible();
  await page.getByLabel("Scenario / Towed").selectOption("true");
  await expect(button("Publish rules")).toHaveCount(0);
  await button("Preview rules").click();
  await expect(page.getByText("Under tow", { exact: true })).toBeVisible();
  await expect(page.getByText("violation / error")).toBeVisible();
  await button("Publish rules").click();
  await expect(page.getByLabel("Release", { exact: true }).locator("option:checked")).toHaveText("Release v3");
  await page.getByLabel("Writing project").selectOption(book.id);
  await button("Preview link").click();
  await button("Confirm change").click();
  await button("Check records against v3 rules").click();
  await expect(page.getByText("violation / error")).toBeVisible();
  await expect(page.getByText("Check before launch / Wren")).toBeVisible();
});
