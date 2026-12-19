// Real Chromium smoke test. Playwright Core is only a verification dependency.
import assert from "node:assert/strict";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [, , executablePath, playwrightModule, port = "8010"] = process.argv;
if (!executablePath || !playwrightModule || !/^\d{1,5}$/.test(port)) {
  throw new Error("Supply the local Chrome executable, Playwright Core module path and optional port.");
}
const { chromium } = await import(pathToFileURL(resolve(playwrightModule)));
const browser = await chromium.launch({ executablePath, headless: true });
const local = `http://127.0.0.1:${port}`;
const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
const errors = [];
const requests = [];
const external = [];
page.on("pageerror", error => errors.push(error.name));
page.on("request", request => {
  if (!request.url().startsWith(local + "/")) external.push(request.url());
  if (request.url() === local + "/api/explorer") requests.push(request.postDataJSON());
});

try {
  await page.goto(local + "/explorer/");
  const concurrent = await page.evaluate(async () => Promise.all(Array.from({ length: 4 }, async () => {
    const response = await fetch("/api/explorer", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ operation: "FindEvents", limit: 1 }),
    });
    return (await response.json()).status;
  })));
  assert.deepEqual(concurrent, ["PARTIAL", "PARTIAL", "PARTIAL", "PARTIAL"]);
  await page.locator('#search [name="class_uid"]').selectOption("2004");
  await page.getByRole("button", { name: "Search graph" }).click();
  await page.locator("#results button").first().waitFor();
  assert.equal(await page.locator("#results button").count(), 9);
  await page.locator("#results button").first().click();
  await page.getByRole("button", { name: "Load normalized evidence" }).waitFor();
  await page.locator("#graph-canvas canvas").first().waitFor();
  const graphCount = await page.locator("#graph-count").textContent();
  assert.match(graphCount, /[1-9]\d* relationships/);
  await page.getByRole("button", { name: "Fit view" }).click();

  await page.getByRole("button", { name: "Load normalized evidence" }).click();
  await page.waitForFunction(() => document.getElementById("trace-status").textContent === "VERIFIED");
  assert.ok(JSON.parse(await page.locator("#normalized").textContent()));
  assert.equal(JSON.parse(await page.locator("#trace").textContent()).traceability.status, "VERIFIED");
  assert.ok(!requests.some(request => request.raw_ordinal !== undefined));

  await page.getByText("Raw log", { exact: true }).click();
  await page.getByRole("button", { name: "Load raw log" }).click();
  await page.locator("#raw").waitFor();
  assert.ok((await page.locator("#raw").textContent()).length > 0);
  assert.equal(await page.locator("#raw > *").count(), 0);
  assert.equal(requests.filter(request => request.raw_ordinal === 0).length, 1);

  await page.getByText("Correlations", { exact: true }).click();
  await page.getByRole("button", { name: "Find correlations" }).click();
  await page.waitForFunction(() => document.getElementById("correlations").textContent.startsWith("{"));
  const correlations = JSON.parse(await page.locator("#correlations").textContent());
  assert.ok(correlations.matches.length > 0);
  assert.ok(correlations.matches.every(match => match.physical_edge === false));
  assert.equal(await page.locator("#graph-count").textContent(), graphCount);

  await page.locator("#related-entities button").first().click();
  await page.getByRole("button", { name: "Expand entity" }).click();
  await page.locator("#results button").first().waitFor();
  assert.equal(await page.locator("#result-title").textContent(), "Connected Events");
  assert.equal(await page.locator("#graph-count").textContent(), graphCount);
  await page.selectOption("#search-kind", "entity");
  await page.getByRole("button", { name: "Search graph" }).click();
  await page.locator("#results button").first().waitFor();
  assert.ok(requests.some(request => request.operation === "FindEntities"));
  assert.deepEqual(errors, []);
  assert.deepEqual(external, []);
  console.log(JSON.stringify({
    status: "PASS", browser: browser.version(), event_search: true, verified_edges: true,
    entity_search: true, entity_expansion: true, normalized_json: true, raw_opt_in: true,
    traceability: true, correlations_separate: true, concurrent_requests: concurrent.length,
    external_request_count: external.length,
  }));
} finally {
  await browser.close();
}
