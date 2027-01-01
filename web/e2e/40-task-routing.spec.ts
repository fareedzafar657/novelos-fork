import { expect, test } from "@playwright/test";

test("a task default survives reload and can be cleared without testing the provider", async ({ page, request }) => {
  const path = "/api/settings";
  const saved = await request.post(path + "/connections", { data: { provider: "codex_cli" } });
  expect(saved.ok()).toBeTruthy();
  const connection = await saved.json();
  const probes: string[] = [];
  page.on("request", req => {
    if (req.url().includes("/connections/" + connection.id + "/")) probes.push(req.url());
  });
  await page.goto("/settings/connections");
  const task = page.getByRole("combobox", { name: "Task", exact: true });
  const route = page.getByRole("combobox", { name: "Text connection" });
  const save = page.getByRole("button", { name: "Save task default" });
  await task.selectOption("check");
  await route.selectOption("codex_cli");
  await page.getByLabel("Model override").fill("review-model");
  await save.click();
  await expect(save).toBeDisabled();
  await expect.poll(async () => (await (await request.get(path + "/tasks")).json())
    .find((r: { task: string }) => r.task === "check").provider).toBe("codex_cli");
  await page.reload();
  await task.selectOption("check");
  await expect(route).toHaveValue("codex_cli");
  await expect(page.getByLabel("Model override")).toHaveValue("review-model");
  await route.selectOption("");
  await save.click();
  await expect.poll(async () => (await (await request.get(path + "/tasks")).json())
    .find((r: { task: string }) => r.task === "check").provider).toBe("");
  expect(probes).toEqual([]);
});
