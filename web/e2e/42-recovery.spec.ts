import { expect, test } from "@playwright/test";

test("restore a scene beside the renumbered chapter and review permanent deletion", async ({ request, page }) => {
  page.setDefaultTimeout(30000);
  const project = await request.post("/api/projects", { data: { title: "Recovery rehearsal" } });
  const { id } = await project.json();
  const url = "/api/projects/" + id + "/chapters";
  // A restored chapter can return 404 until the background request commits.
  async function readChapter(n: number) {
    const response = await request.get(url + "/" + n, { maxRetries: 2 });
    if (response.status() === 404) return null;
    expect(response.ok(), await response.text()).toBeTruthy();
    return response.json();
  }
  const first = await request.post(url, { data: { title: "Orchard", text: "Frost.\n\n* * *\n\nThaw." } });
  await request.post(url, { data: { title: "Spring", text: "New writing." } });
  expect((await request.delete(url + "/1")).ok()).toBeTruthy();
  await page.goto("/");
  await expect(page.locator(`a[href="/p/${id}"]`).first()).toBeVisible();
  const chapter = await first.json();
  await page.evaluate(key => localStorage.setItem(key, "{}"), "novelos:draft:v1:" + id + ":" + chapter.id + ":local");
  await page.getByText("Recycle bin and retention", { exact: true }).click();
  const review = page.getByRole("button", { name: "Review", exact: true });
  await review.click();
  await expect(page.getByText(/local editing draft/)).toBeVisible();
  await page.getByRole("button", { name: "Copy scene 2" }).click();
  await expect.poll(async () => (await readChapter(2))?.text).toBe("Thaw.");
  expect((await readChapter(1))?.text).toBe("New writing.");
  await expect(page.getByRole("button", { name: "Copy scene 2" })).toBeHidden();
  await review.click();
  await expect(page.getByText(/Recorded backup exports/)).toBeVisible();
  await page.getByRole("button", { name: "Delete permanently" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "Restore chapter" }).click();
  await expect.poll(async () => (await readChapter(3))?.title).toBe("Orchard");
});
