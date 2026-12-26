import { expect, test } from "@playwright/test";

test("link separate books to edited templates, resolve shared aliases and reverse a link", async ({ request, page }) => {
  const create = async (title: string) => (await request.post("/api/projects", { data: { title } })).json();
  const a = await create("One");
  const b = await create("Two");
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  const project = page.getByLabel("Writing project");
  async function link(id: string, result: string) {
    await project.selectOption(id);
    await button("Preview link").click();
    await button("Confirm change").click();
    await page.getByLabel(/Look up an alias/).fill("Konoha");
    await button("Resolve alias").click();
    await expect(page.locator('p[role="status"]').filter({ hasText: result })).toBeVisible();
  }
  await page.goto("/");
  await page.getByRole("link", { name: "Universes", exact: true }).first().click();
  await button("Use Naruto template").click();
  await expect(page.getByLabel("Universe name")).toHaveValue("Naruto");
  await button("Create universe").click();
  await link(a.id, "Konohagakure");
  await button("New universe").click();
  await page.getByLabel("Universe name").fill("Orchard");
  await button("Add alias").click();
  await page.getByLabel("Alias 1", { exact: true }).fill("Konoha");
  await page.getByLabel("Preferred name 1").fill("A passenger");
  await button("Create universe").click();
  await expect(page.getByRole("heading", { name: "Orchard" })).toBeVisible();
  await link(b.id, "A passenger");
  await project.selectOption(a.id);
  await button("Open linked release").click();
  await expect(page.getByRole("heading", { name: "Naruto" })).toBeVisible();
  await project.selectOption(a.id);
  await button("Preview unlink").click();
  await button("Cancel").click();
  await button("Preview unlink").click();
  await button("Confirm change").click();
  await expect(button("Preview link")).toBeVisible();
  expect((await (await request.get("/api/projects/" + a.id)).json()).universe).toBeNull();
  expect((await (await request.get("/api/projects/" + b.id)).json()).universe.name).toBe("Orchard");

  await page.getByLabel("Import JSON template").setInputFiles({
    name: "custom.json", mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify({ format_version: 1, name: "Imported" })),
  });
  await page.getByLabel("Universe name").fill("Edited template");
  await button("Create universe").click();
  await button("Edit as new release").click();
  await page.getByLabel("Description").fill("Second version");
  await button("Save new release").click();
  await expect(page.getByText("Second version")).toBeVisible();
  await page.getByLabel("Release", { exact: true }).selectOption({ label: "Release v1" });
  await expect(page.getByText("Second version")).toHaveCount(0);
});
