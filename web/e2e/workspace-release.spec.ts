import { expect, test } from "@playwright/test";
import { createBook, getChapter } from "./helpers";

test("R1 preserves unlinked books and rejects stale review across book switches", async ({ page, request }) => {
  const books = await Promise.all(["R1 East", "R1 West"].map(title => createBook(request, title)));
  const root = (id: string) => `/api/projects/${id}`;
  const original = ['"As you know, snow fell."', "Snow melted."];
  for (const [i, id] of books.entries()) {
    expect((await request.post(root(id) + "/chapters", { data: { text: original[i] } })).ok()).toBeTruthy();
    expect((await (await request.get(root(id))).json()).universe).toBeNull();
  }
  const cue = page.getByText(/Check a speech for exposition/);
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  for (const i of [0, 1, 0]) {
    await page.goto(`/p/${books[i]}/continuity`);
    await button("Manuscript review").press("Enter");
    await button("Review manuscript").press("Enter");
    await expect(page.getByText("Saved manuscript report", { exact: true })).toBeVisible();
    await expect(cue).toHaveCount(i === 0 ? 1 : 0);
    expect((await getChapter(request, books[i], 1)).text).toBe(original[i]);
  }

  await page.goto(`/p/${books[0]}/write/1`);
  const editor = page.locator(".prose-book");
  await expect(editor).toContainText("snow fell");
  await editor.press("Control+End");
  await page.keyboard.type(" At dawn.");
  await expect.poll(async () => (await getChapter(request, books[0], 1)).text).toContain("At dawn.");
  await page.reload();
  await expect(editor).toContainText("At dawn.");
  const result = await request.get(root(books[0]) + "/manuscript-review");
  expect(await result.json()).toMatchObject({ stale: true, report: null });
  expect((await getChapter(request, books[1], 1)).text).toBe(original[1]);
});
