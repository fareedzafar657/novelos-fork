import { expect, test } from "@playwright/test";

test("cancel a source, register a private copy and keep the other book isolated", async ({ page, request }) => {
  const create = async (title: string) => (await request.post("/api/projects", { data: { title } })).json();
  const a = await create("Orchard");
  const b = await create("Mountain");
  const before = await (await request.get("/api/projects")).json();
  let uploads = 0;
  page.on("request", r => { if (r.url().endsWith("/register")) uploads++; });
  await page.goto("/sources");
  await page.getByLabel("Intended use").selectOption("reading");
  const owner = page.getByLabel("Writing project");
  await owner.selectOption(a.id);
  const click = (name: string) => page.getByRole("button", { name, exact: true }).click();
  async function preview() {
    await page.getByLabel("Source title").fill("Private notes");
    await page.getByLabel("Edition").fill("First");
    await page.getByLabel("Revision", { exact: true }).fill("Seven");
    await page.getByLabel(/Locator/).fill("Pages 2 to 5");
    await page.getByLabel("Storage").selectOption("managed");
    await page.locator('input[type="file"]').setInputFiles({
      name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("A private note"),
    });
    await page.getByLabel(/retain/).check();
    await click("Preview source");
    await expect(page.getByText("Review registration")).toBeVisible();
  }
  await preview();
  await click("Cancel");
  expect(uploads).toBe(0);
  await preview();
  await click("Confirm registration");
  await expect(page.locator("article")).toContainText("Private notes");
  await preview();
  await expect(page.getByText(/Possible duplicate/)).toBeVisible();
  await click("Cancel");
  await owner.selectOption(b.id);
  await expect(page.getByText(/No registrations/)).toBeVisible();
  expect(uploads).toBe(1);
  expect(await (await request.get("/api/projects")).json()).toHaveLength(before.length);
});
