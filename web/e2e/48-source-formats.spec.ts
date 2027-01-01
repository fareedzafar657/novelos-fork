import { expect, test } from "@playwright/test";

test("review a mixed batch, preserve cells and retry only the failed source", async ({ page, request }) => {
  const project = await (await request.post("/api/projects", { data: { title: "Field guide" } })).json();
  const processed: string[] = [];
  page.on("request", req => { if (req.url().endsWith("/extract")) processed.push(req.url()); });
  await page.goto("/sources");
  await page.getByLabel("Intended use").selectOption("research");
  await page.getByLabel("Writing project").selectOption(project.id);
  const click = (name: string) => page.getByRole("button", { name, exact: true }).click();
  await click("Register multiple files");
  await page.getByLabel("Shared edition").fill("English");
  await page.getByLabel("Shared revision").fill("One");
  await page.getByLabel("Allow retention and extraction for each file").check();
  await page.getByLabel("Choose up to 20 files").setInputFiles([
    { name: "measurements.csv", mimeType: "text/csv", buffer: Buffer.from("ID,Height (cm)\n001,12\n* estimate,") },
    { name: "broken.pdf", mimeType: "application/pdf", buffer: Buffer.from("broken") },
  ]);
  await click("Register remaining files");
  await click("Done");
  await page.getByRole("checkbox", { name: /measurements/ }).check();
  await page.getByRole("checkbox", { name: /broken/ }).check();
  await click("Process selected (2)");
  await expect(page.getByRole("table")).toContainText("Height (cm)", { timeout: 90000 });
  await expect(page.getByRole("table")).toContainText("001");
  await expect(page.getByRole("table")).toContainText("* estimate");
  await click("Retry failed (1)");
  await expect(page.getByText(/Failed Unreadable/)).toBeVisible({ timeout: 45000 });
  expect(processed).toHaveLength(3);
  expect(new Set(processed).size).toBe(2);
  await page.reload();
  await page.getByLabel("Intended use").selectOption("research");
  await page.getByLabel("Writing project").selectOption(project.id);
  await click("Open preview");
  await expect(page.getByRole("table")).toContainText("Height (cm)");
});
