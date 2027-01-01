import { expect, test } from "./startup";

test("book permissions persist independently of studio test permissions", async ({ page, request }) => {
  // A cold development build can outlast the action budget on this machine.
  page.setDefaultNavigationTimeout(90_000);
  page.setDefaultTimeout(20_000);
  const project = await request.post("/api/projects", { data: { title: "Permissions rehearsal" } });
  expect(project.ok()).toBeTruthy();
  const { id } = await project.json();
  await page.goto("/settings/connections");
  await page.getByText("Permissions and spending", { exact: true }).click();
  await page.getByRole("combobox", { name: "Workspace", exact: true }).selectOption(id);
  await page.getByLabel("Limit in USD").fill("2.5");
  await page.getByRole("button", { name: "Add limit" }).click();
  await expect(page.getByText(/of \$2.50/)).toBeVisible();
  await page.getByRole("combobox", { name: "Provider", exact: true }).selectOption("codex_cli");
  await page.getByRole("combobox", { name: "Billing" }).selectOption("subscription");
  await page.getByLabel("Approve background only").check();
  await page.getByLabel("Allow manuscript content").check();
  await page.getByLabel("Allow source material").check();
  await page.getByRole("button", { name: "Approve operation" }).click();
  const revoke = page.getByRole("button", { name: "Revoke", exact: true });
  await expect(revoke).toBeVisible();
  await page.reload();
  await page.getByText("Permissions and spending", { exact: true }).click();
  await expect(page.getByText("No operations approved.")).toBeVisible();
  await page.getByRole("combobox", { name: "Workspace", exact: true }).selectOption(id);
  await revoke.click();
  await expect(page.getByText("No operations approved.")).toBeVisible();
});
