import { expect, test } from "@playwright/test";
import { createBook, getChapter } from "./helpers";

test("an open evidence card expires after an external correction without changing the question", async ({ request, page }) => {
  const id = await createBook(request, "Changing evidence");
  const root = "/api/projects/" + id;
  const memory = await (await request.post(root + "/memory", { data: { content: "Lantern shines green." } })).json();
  await page.goto("/p/" + id + "/research");
  const drawer = page.getByLabel("Evidence review");
  const question = drawer.getByLabel("Evidence question");
  await question.fill("Lantern");
  await question.press("Enter");
  await expect(drawer.getByText("Lantern shines green.", { exact: true }).first()).toBeVisible();
  expect((await request.patch(root + "/memory/" + memory.id, { data: { content: "Lantern shines blue." } })).ok()).toBeTruthy();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(drawer.getByRole("alert")).toContainText("Evidence changed");
  await expect(drawer).not.toContainText("Lantern shines green.");
  await expect(drawer).not.toContainText("Lantern shines blue.");
  await expect(question).toHaveValue("Lantern");
  await question.press("Enter");
  await expect(drawer.getByText("Lantern shines blue.", { exact: true }).first()).toBeVisible();
  expect(await (await request.get(root + "/runs")).json()).toEqual([]);
});

test("protecting a book withdraws an open writing preview", async ({ request, page }) => {
  const id = await createBook(request, "Private switch");
  const root = "/api/projects/" + id;
  const text = "The lamp was lit.";
  expect((await request.post(root + "/chapters", { data: { text } })).ok()).toBeTruthy();
  await page.goto("/p/" + id + "/write/1");
  const editor = page.locator(".prose-book");
  await expect(editor).toHaveText(text);
  await editor.press("Control+End");
  await page.getByRole("combobox", { name: "Writing mode" }).selectOption("copilot");
  await page.getByRole("button", { name: "Suggest continuation" }).click();
  const preview = page.getByRole("region", { name: "Writing preview" });
  await expect(preview).toBeVisible();
  const check = page.waitForResponse("**/writing/status");
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  expect(await (await check).json()).toEqual({ current: true });
  await expect(preview).toBeVisible();
  expect((await request.post(root + "/access/protect")).ok()).toBeTruthy();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(preview).toHaveCount(0);
  await expect(page.getByText(/writing preview is out of date/i)).toBeVisible();
  await expect(page.getByRole("button", { name: "Accept change" })).toHaveCount(0);
  expect((await getChapter(request, id, 1)).text).toBe(text);
});
