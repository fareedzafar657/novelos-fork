import { expect, test } from "@playwright/test";
import { createBook, getChapter } from "./helpers";

test("failed autosave survives reload and conflict resolution preserves both copies", async ({ page, request }) => {
  const project = await createBook(request, "Recovery rehearsal");
  const path = `/api/projects/${project}/chapters`;
  const result = await request.post(path, { data: { title: "Both copies" } });
  const chapter = await result.json();
  const url = path + "/1";
  await page.goto(`/p/${project}/write/1`);
  const editor = page.locator(".ProseMirror");
  await expect(editor).toBeVisible();
  await page.route("**" + url, route => route.request().method() === "PATCH" ? route.abort() : route.continue());
  await editor.fill("Local 雪🌲");
  await expect(page.getByText("Save failed. Retry now")).toBeVisible();
  await page.close();
  const other = await request.patch(url, { data: {
    chapter_id: chapter.id, expected_revision: chapter.revision, operation_id: "other", text: "Remote copy",
  } });
  expect(other.ok()).toBeTruthy();
  const reopened = await page.context().newPage();
  await reopened.goto(`/p/${project}/write/1`);
  const review = reopened.getByRole("alert").filter({ hasText: "Review a local draft" });
  await expect(review).toContainText("Local 雪🌲");
  await expect(review).toContainText("Remote copy");
  expect((await getChapter(request, project, 1)).text).toBe("Remote copy");
  await review.getByRole("button", { name: "Use local changes" }).click();
  await expect.poll(async () => (await getChapter(request, project, 1)).text).toBe("Local 雪🌲");
  const history = await (await request.get(url + "/versions")).json();
  expect(history).toContainEqual(expect.objectContaining({ text: "Remote copy", note: "Before resolving conflict" }));
  await reopened.reload();
  await expect(reopened.getByRole("switch", { name: "Quiet mode" })).toBeEnabled();
  await expect(reopened.locator(".ProseMirror")).toHaveText("Local 雪🌲");
  await expect(reopened.getByText("Review a local draft", { exact: false })).toHaveCount(0);
});
