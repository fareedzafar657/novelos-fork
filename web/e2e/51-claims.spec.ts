import { expect, test } from "@playwright/test";

test("review a library claim and keep an intentional book deviation separate", async ({ page, request }) => {
  const post = async (url: string, data: unknown) => {
    const res = await request.post("/api" + url, { data });
    expect(res.ok()).toBeTruthy();
    return res.json();
  };
  const library = await post("/universes", { name: "Field Atlas", format_version: 1 });
  const book = await post("/projects", { title: "Journey" });
  const root = "/sources/library/" + library.universe_id;
  const metadata = { title: "Survey", edition: "First", revision: "1", family: "guide", storage: "reference",
    destination: "candidate", locator: "p. 14" };
  const { confirmation } = await post(root + "/preview", metadata);
  expect((await request.post("/api" + root + "/register", {
    multipart: { metadata: JSON.stringify(metadata), confirmation },
  })).ok()).toBeTruthy();
  await page.goto("/universes");
  await page.getByRole("button", { name: /Field Atlas/ }).click();
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  const label = (name: string) => page.getByLabel(name, { exact: true });
  await page.getByText("Claims and evidence · v1").click();
  await page.getByText("Add a claim", { exact: true }).click();
  await page.getByLabel("Library source").selectOption({ index: 1 });
  for (const [key, value] of Object.entries({ Domain: "Places", Subject: "Arch", Attribute: "name", Value: "East", "Evidence quality %": "92" }))
    await label(key).fill(value);
  await button("Submit claim").click();
  await label("Review Arch name East").check();
  await label("Reason for this decision").fill("Survey checked");
  await button("approve (1)").click();
  await expect(page.getByText("Release preview · 1 changed facts")).toBeVisible();
  await label("Reason for this decision").fill("Publish survey");
  await button("Publish evidence release").click();
  await expect(page.getByText("Claims and evidence · v2")).toBeVisible();
  await page.getByRole("combobox", { name: "Writing project" }).selectOption(book.id);
  await button("Preview link").click();
  await button("Confirm change").click();
  await expect(page.getByText("Book evidence · pinned · v2")).toBeVisible();
  const research = await page.context().newPage();
  await research.goto(`/p/${book.id}/research`);
  await research.getByLabel("Evidence question").fill("Arch name");
  await research.getByRole("button", { name: "Check evidence" }).click();
  const answer = research.getByRole("region", { name: "Cited answer" });
  await expect(answer.getByText("Answer · East")).toBeVisible();
  await answer.getByRole("button", { name: /Survey.*First r1.*p\. 14/ }).press("Enter");
  await expect(research.getByText("Selected for this fact")).toBeVisible();
  await research.close();
  await page.getByRole("combobox", { name: "Writing project" }).selectOption(book.id);
  await page.getByText("Book evidence · pinned · v2").click();
  await label("Reason for this decision").fill("Alternate history");
  await page.getByText(/Places \/ Arch \/ name — East/).click();
  await label("Intentional deviation").fill("South");
  await button("Save for this book").click();
  await expect(page.getByText(/In this book only · South/)).toBeVisible();
  const state = await (await request.get("/api/universes/" + library.universe_id + "/evidence")).json();
  expect(JSON.stringify(state)).not.toContain("South");
});
