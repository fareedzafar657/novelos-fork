import { expect, test as base, type Request } from "@playwright/test";

export { expect };

// Observe the original navigation, including reloads. A retry could hide a
// broken first load or replay an edit. Keep API payloads out of diagnostics.
export const test = base.extend({
  page: async ({ page }, runTest, testInfo) => {
    const chunks: string[] = [];
    const faults = new Set<string>();
    const frames: string[] = [];
    const started = Date.now();

    function record(request: Request, result: string, failed: boolean) {
      const path = new URL(request.url()).pathname;
      if (!path.startsWith("/_next/static/chunks/")) return;
      const line = `${Date.now() - started}ms ${result} ${path}`;
      // Response headers can report 200 before Chrome rejects a truncated body.
      // Put failures first so the list reporter cannot truncate the diagnosis.
      if (failed && request.resourceType() === "script" && result !== "net::ERR_ABORTED") {
        faults.add(line);
      } else {
        chunks.push(line);
      }
    }

    page.on("response", response => record(response.request(), String(response.status()), response.status() >= 400));
    page.on("requestfailed", request => record(request, request.failure()?.errorText ?? "failed", true));
    function check(message: string) {
      if (/ChunkLoadError|Loading chunk .* failed|Failed to fetch dynamically imported module/.test(message)) {
        faults.add("JavaScript chunk failed to load");
      }
      if (message.includes("state update on a component that hasn't mounted yet")) {
        faults.add("React update before mount");
      }
    }
    page.on("pageerror", error => check(error.message));
    page.on("console", message => {
      if (message.type() === "error") check(message.text());
    });

    // Next's forwarded console message loses the original component stack.
    // Chromium exposes call frames without patching console.error in the app.
    const session = await page.context().newCDPSession(page);
    session.on("Runtime.consoleAPICalled", ({ type, args, stackTrace }) => {
      if (type !== "error" || !args.some(arg => String(arg.value).includes("hasn't mounted yet"))) return;
      for (const frame of stackTrace?.callFrames ?? []) {
        frames.push(`${frame.functionName} ${frame.url.split("?")[0]}:${frame.lineNumber + 1}`);
      }
    });
    await session.send("Runtime.enable");
    await runTest(page);
    if (faults.size || testInfo.status !== testInfo.expectedStatus) {
      await testInfo.attach("browser-startup", {
        body: [...faults, ...frames, ...chunks].join("\n"),
        contentType: "text/plain",
      });
    }
    expect([...faults], "Browser startup errors (see browser-startup attachment)").toEqual([]);
  },
});
