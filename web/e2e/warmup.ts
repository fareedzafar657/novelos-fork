import { chromium, type FullConfig } from "@playwright/test";

// Exercise a cold compile and client hydration separately from the timed scenarios.
// No retries, seeded books or shared cookies. A broken startup fails the suite.
export default async function warmup(config: FullConfig) {
  const { baseURL, channel } = config.projects[0].use;
  if (!baseURL) throw new Error("Missing E2E base URL");
  const browser = await chromium.launch({ channel });
  const start = Date.now();
  try {
    const page = await browser.newPage({ baseURL });
    page.on("pageerror", error => console.error(error.message));
    const response = await page.goto("/", { waitUntil: "domcontentloaded", timeout: 300_000 });
    if (!response?.ok()) throw new Error(`Library startup failed (${response?.status()})`);
    await page.getByRole("region", { name: "Start your book" }).waitFor({ timeout: 90_000 });
    console.log(`Cold library ready in ${Date.now() - start} ms`);
  } finally {
    await browser.close();
  }
}
