import { expect, test } from "@playwright/test";
import { createBook } from "./helpers";

test("preview a delay, search by alias and save a separate timeline", async ({ page, request }) => {
  page.setDefaultTimeout(30_000);
  const id = await createBook(request, "World timing");
  await page.goto(`/p/${id}/timeline`);
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await button("Try a practice itinerary").click();
  await button("Save timeline").click();
  await expect(page.getByText("Age 11–12", { exact: true })).toBeVisible();
  await page.getByText("Depart Reed Post · leave", { exact: true }).click();
  await page.getByLabel(/earliest/i).filter({ visible: true }).fill("0012-10-09T08:00");
  await button("Preview").click();
  await expect(page.getByText("Age 12", { exact: true })).toBeVisible();
  await expect(page.getByText("impossible", { exact: true }).first()).toBeVisible();
  await page.getByLabel("Geography search").fill("East Arch");
  await button("Search").click();
  await expect(page.getByText("Reed Post", { exact: true })).toHaveCount(0);
  await expect(page.getByText("East Gate", { exact: true })).toBeVisible();
  await page.getByLabel("Alternative ID").fill("delayed");
  await button("Save as alternative").click();
  const variant = page.getByLabel("Timeline variant");
  await expect(variant).toHaveValue("delayed");
  await variant.selectOption("main");
  await expect(page.getByText("Age 11–12", { exact: true })).toBeVisible();
  await button("Show narrative order").click();
  await expect(button("Show chronological order")).toBeVisible();
});
