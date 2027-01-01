import { expect, test } from "@playwright/test";
import { createBook } from "./helpers";

test("book-scoped bilingual search remains usable without an encoder", async ({ page, request }) => {
  const id = await createBook(request, "Search rehearsal");
  const other = await createBook(request, "Unrelated");
  expect((await request.post("/api/projects/" + id + "/memory", { data: { content: "川の東に橋がある。" } })).ok()).toBeTruthy();
  await page.goto("/settings/connections");
  await page.getByText("Search and embedding indexes", { exact: true }).click();
  await page.getByLabel("Search book").selectOption(id);
  await page.getByLabel("Search question").fill("橋はどこ？");
  await page.getByLabel("Method", { exact: false }).filter({ has: page.locator("option[value=hybrid]") }).selectOption("hybrid");
  await page.getByRole("button", { name: "Run search" }).click();
  await expect(page.getByText("川の東に橋がある。", { exact: true })).toBeVisible();
  await expect(page.getByText(/Showing keyword matches/)).toBeVisible();
  await page.getByLabel("Search book").selectOption(other);
  await expect(page.getByText("川の東に橋がある。", { exact: true })).toHaveCount(0);
});
