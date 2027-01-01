import { expect, test } from "@playwright/test";

test("inspect deployment options and rehearse a workspace without changing the book", async ({ request, page }) => {
  const response = await request.post("/api/projects", { data: { title: "Setup rehearsal" } });
  const { id } = await response.json();
  await page.goto("/");
  await page.getByText("Workspace setup and backup checks", { exact: true }).click();
  await page.getByRole("button", { name: "Hybrid", exact: true }).click();
  await expect(page.getByText(/separate PostgreSQL container/)).toBeVisible();
  await page.getByRole("button", { name: "Continue to database" }).click();
  await expect(page.getByText(/compose.pgvector.yaml/)).toBeVisible();
  await page.getByRole("button", { name: "Continue to backup" }).click();
  await expect(page.getByText(/Cloud upload is off/)).toBeVisible();
  const backup = page.getByRole("button", { name: "Back up and verify" });
  if (process.env.E2E_WORKSPACE_REHEARSAL === "1") {
    await backup.click();
    await expect(page.getByText(/Verified in isolation/)).toBeVisible();
    const preview = page.getByRole("button", { name: "Preview restore" });
    await preview.click();
    await expect(page.getByText(/Working data unchanged/)).toBeVisible();
  }
  expect((await request.get("/api/projects/" + id)).ok()).toBeTruthy();
});
