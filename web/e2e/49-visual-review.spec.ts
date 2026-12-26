import { expect, test } from "@playwright/test";

test("detect panel order and reopen a corrected region without publishing", async ({ page, request }) => {
  const book = await (await request.post("/api/projects", { data: { title: "Paper trial" } })).json();
  await page.goto("/sources");
  const png = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 320; canvas.height = 180;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = "white";
    ctx.fillRect(0, 0, 320, 180);
    ctx.lineWidth = 4;
    ctx.strokeRect(10, 10, 140, 160);
    ctx.strokeRect(170, 10, 140, 160);
    return canvas.toDataURL().split(",")[1];
  });
  const button = (name: string) => page.getByRole("button", { name, exact: true }).click();
  await page.getByLabel("Intended use").selectOption("research");
  await page.getByLabel("Writing project").selectOption(book.id);
  await page.getByLabel("Source title").fill("Silent panels");
  await page.getByLabel("Source family").selectOption("manga");
  await page.getByLabel("Edition").fill("Trial");
  await page.getByLabel("Revision", { exact: true }).fill("1");
  await page.getByLabel(/Locator/).fill("Page 12");
  await page.getByLabel("Storage").selectOption("managed");
  await page.locator('input[type="file"]').setInputFiles({
    name: "page.png", mimeType: "image/png", buffer: Buffer.from(png, "base64"),
  });
  await page.getByLabel(/retain/).check();
  await page.getByRole("checkbox", { name: "extract" }).check();
  await button("Preview source");
  await button("Confirm registration");
  await button("Inspect");
  await button("Review panels");
  await button("Panel 1");
  const observation = page.getByLabel("Visible details and actions");
  await observation.fill("A thread extends.");
  await button("Save reading");
  await button("Panel 2");
  await button("Reopen region");
  await expect(observation).toHaveValue("A thread extends.");
  await observation.fill("A wire extends.");
  await button("Save reading");
  await expect(page.getByText("Reading history / 2")).toBeVisible();
  await expect(page.getByText(/earlier version/)).toBeVisible();
});
