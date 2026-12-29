import { expect, test } from "@playwright/test";
import { createBook } from "./helpers";

test("the owner reviews, previews and revokes a memory without sending a provider request", async ({ page, request }) => {
  const id = await createBook(request, "Disclosure rehearsal");
  const base = "/api/projects/" + id;
  const ch = await request.post(base + "/chapters", { data: { title: "Flashback" } });
  expect(ch.ok()).toBeTruthy();
  const memory = await request.post(base + "/memory", { data: { content: "A lamp must remain lit" } });
  expect(memory.ok()).toBeTruthy();
  await page.goto(`/p/${id}/memory`);
  await page.getByRole("button", { name: "Review protection options" }).click();
  await page.getByRole("button", { name: "Protect book" }).click();
  await expect(page.getByText("Private to the studio until approved.")).toBeVisible();
  await page.getByRole("button", { name: "Save scene boundary" }).click();
  const preview = page.getByRole("button", { name: "Preview context" });
  await expect(preview).toBeEnabled();
  const agent = await page.getByLabel("Preview agent").locator("option:checked").innerText();
  for (const name of ["Reader", "Narrator", agent]) {
    await page.getByRole("checkbox", { name, exact: true }).check();
  }
  await page.getByRole("button", { name: "Approve access" }).click();
  await expect(page.getByRole("button", { name: "Revoke access" })).toBeVisible();
  await preview.click();
  const result = page.getByLabel("Approved context");
  await expect(result).toContainText("A lamp must remain lit");
  const task = page.getByLabel("Preview audience");
  for (const value of ["plan", "edit", "revise", "check", "voice", "chat"]) {
    await task.selectOption(value);
    await expect(result).toHaveCount(0);
    await preview.click();
    await expect(result).toBeVisible();
    if (value === "plan") await expect(result).not.toContainText("A lamp must remain lit");
    else await expect(result).toContainText("A lamp must remain lit");
  }
  await page.getByRole("button", { name: "Revoke access" }).click();
  await expect(result).toHaveCount(0);
  await expect(page.getByText("Private to the studio until approved.")).toBeVisible();
  await preview.click();
  await expect(result).toBeVisible();
  await expect(result).not.toContainText("A lamp must remain lit");
  expect(await (await request.get(base + "/runs")).json()).toEqual([]);
});
