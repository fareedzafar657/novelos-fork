import { expect, test } from "@playwright/test";
import { createBook } from "./helpers";

test("scope a style check and preserve an intentional variation", async ({ page, request }) => {
  page.setDefaultTimeout(30_000);
  const id = await createBook(request, "Style profiles");
  const ch = await (await request.post(`/api/projects/${id}/chapters`, {
    data: { text: "I waited by the old gate. ".repeat(50) },
  })).json();
  await page.goto(`/p/${id}/voice`);
  await expect(page.getByText("No writing samples yet", { exact: true })).toBeVisible();
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await button("Scoped style profiles").click();
  await page.getByRole("textbox", { name: "Profile name" }).fill("Quiet scenes");
  await page.getByRole("checkbox", { name: /Automatically analyze/ }).check();
  await button("Save profile version").click();
  await expect(page.getByText("300 weighted tokens / descriptive", { exact: true })).toBeVisible();
  await page.getByRole("combobox", { name: "Saved chapter" }).selectOption(ch.id);
  await button("Check against saved profile").click();
  await expect(page.getByText("Similarity 100/100")).toBeVisible();
  await page.getByRole("textbox", { name: "Intentional variation" }).fill("Flashback");
  await button("Save passage exception").click();
  await expect(page.getByRole("combobox", { name: "Inspect version" })).toHaveValue("2");
  await expect(page.getByText(/Intentional variation .* Flashback/)).toBeVisible();
  await page.getByRole("combobox", { name: "Inspect version" }).selectOption("1");
  await expect(page.getByText(/Intentional variation .* Flashback/)).toHaveCount(0);
});
