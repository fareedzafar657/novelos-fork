import { expect, test } from "@playwright/test";

test("restore a scene beside the renumbered chapter and review permanent deletion", async ({ request, page }) => {
  page.setDefaultTimeout(30000);
  const project = await request.post("/api/projects", { data: { title: "Recovery rehearsal" } });
  const { id } = await project.json();
  const url = "/api/projects/" + id + "/chapters";
  const first = await request.post(url, { data: { title: "Orchard", text: "Frost.\n\n* * *\n\nThaw." } });
  await request.post(url, { data: { title: "Spring", text: "New writing." } });
  expect((await request.delete(url + "/1")).ok()).toBeTruthy();
  await page.goto("/");
  const chapter = await first.json();
  await page.evaluate(key => localStorage.setItem(key, "{}"), "novelos:draft:v1:" + id + ":" + chapter.id + ":local");
  await page.getByText("Recycle bin and retention", { exact: true }).click();
  const review = page.getByRole("button", { name: "Review", exact: true });
  await review.click();
  await expect(page.getByText(/local editing draft/)).toBeVisible();
  await page.getByRole("button", { name: "Copy scene 2" }).click();
  await expect.poll(async () => (await (await request.get(url + "/2")).json()).text).toBe("Thaw.");
  expect((await (await request.get(url + "/1")).json()).text).toBe("New writing.");
  await expect(page.getByRole("button", { name: "Copy scene 2" })).toBeHidden();
  await review.click();
  await expect(page.getByText(/Recorded backup exports/)).toBeVisible();
  await page.getByRole("button", { name: "Delete permanently" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "Restore chapter" }).click();
  await expect.poll(async () => (await (await request.get(url + "/3")).json()).title).toBe("Orchard");
});
