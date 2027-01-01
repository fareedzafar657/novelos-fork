import { expect, test } from "@playwright/test";
import { createBook } from "./helpers";

test("approve a cited observation then isolate it when the passage disappears", async ({ request, page }) => {
  const id = await createBook(request, "Passage review");
  const path = "/api/projects/" + id;
  const chapter = await request.post(path + "/chapters", { data: { text: "The bridge fell.", title: "Crossing" } });
  expect(chapter.ok()).toBeTruthy();
  const ch = await chapter.json();
  await page.goto("/p/" + id + "/memory");
  await page.getByText("Story evidence and open questions").click();
  await page.getByText("Record an observation, question, idea or ruling").click();
  await page.getByLabel("Statement or question").fill("No crossing");
  await page.getByLabel("Reasoning and assumptions").fill("Confirmed in manuscript");
  await page.getByLabel("Supporting evidence").selectOption("c:" + ch.id);
  await page.getByLabel("Exact passage").fill("The bridge fell.");
  await page.getByRole("button", { name: "Add for review" }).click();
  await page.getByText("pending · No crossing", { exact: true }).click();
  await page.getByLabel("Review reason").fill("Read the passage");
  await page.getByRole("button", { name: "Approve record" }).click();
  await expect(page.getByText("Needs review · 0")).toBeVisible();
  const recall = async () => (await request.post(path + "/memory/recall", { data: { query: "crossing" } })).json();
  expect(await recall()).toEqual(expect.arrayContaining([expect.objectContaining({ content: "No crossing" })]));
  expect((await request.patch(path + "/chapters/" + ch.number, { data: { text: "The bridge stands." } })).ok()).toBeTruthy();
  await page.getByRole("button", { name: "Refresh evidence" }).click();
  await expect(page.getByText("unsupported · No crossing")).toBeVisible();
  expect(await recall()).toEqual([]);
});
