import { expect, test } from "@playwright/test";
import { createBook } from "./helpers";

test("a private bookmark becomes only a reviewed proposal and can be withdrawn", async ({ page, request }) => {
  const id = await createBook(request, "Shelf rehearsal");
  const root = `/api/sources/book/${id}`;
  const metadata = { destination: "reading", family: "fanfiction", title: "Field notes", edition: "First",
    revision: "1", locator: "Work", storage: "reference" };
  const preview = await request.post(root + "/preview", { data: metadata });
  expect(preview.ok()).toBeTruthy();
  const saved = await request.post(root + "/register", {
    multipart: { metadata: JSON.stringify(metadata), confirmation: (await preview.json()).confirmation },
  });
  expect(saved.ok()).toBeTruthy();
  const work = await saved.json();
  await page.goto(`/p/${id}/research`);
  await page.getByRole("button", { name: "Private fanfiction references" }).click();
  await page.getByLabel("Private work").selectOption(work.id);
  await page.getByLabel("Location in chapter").fill("Opening");
  await page.getByLabel("Reading note", { exact: true }).fill("SECRETorchid77");
  await page.getByLabel("Note tags").fill("tone, suspense");
  await page.getByRole("button", { name: "Save note" }).click();
  await expect(page.getByText("SECRETorchid77")).toBeVisible();
  await expect(page.getByText("Adapt an idea")).toHaveCount(0);
  await page.getByLabel("Local note analysis").check();
  await page.getByLabel("Allow idea proposals").check();
  await page.getByRole("button", { name: "Save access" }).click();
  await page.getByLabel("Search private notes").fill("suspense");
  await page.getByRole("button", { name: "Analyze matches" }).click();
  await expect(page.getByText(/Notes only · Chapters represented: 1/)).toBeVisible();
  await page.getByText("Adapt an idea").click();
  const idea = "Build tension by postponing a decision until dawn.";
  await page.getByLabel("Abstract idea").fill(idea);
  await page.getByRole("button", { name: "Preview proposal" }).click();
  await expect(page.getByText(/Pending idea for Shelf rehearsal/)).toBeVisible();
  await page.getByRole("button", { name: "Approve proposal" }).click();
  await expect(page.getByText("View in Story Review")).toBeVisible();
  const story = await (await request.get(`/api/projects/${id}/story`)).json();
  expect(story.items[0].content).toBe(idea);
  expect(JSON.stringify(story)).not.toContain("SECRETorchid77");
  await page.getByRole("button", { name: "Withdraw proposal" }).click();
  await expect(page.getByText("View in Story Review")).toHaveCount(0);
  expect((await (await request.get(`/api/projects/${id}/story`)).json()).items).toHaveLength(0);
});
