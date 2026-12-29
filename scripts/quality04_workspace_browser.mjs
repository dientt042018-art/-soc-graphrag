// Isolated Chromium smoke test using the existing repo Playwright dependency.
import assert from "node:assert/strict";
import { readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [executablePath, playwrightModule, port = "5194", artifact = "quality04-browser-acceptance.json"] = process.argv.slice(2);
const { chromium } = await import(pathToFileURL(resolve(playwrightModule)));
const registered = JSON.parse(await readFile("data/quality02d-preregistered.json", "utf8"));
const corpus = JSON.parse((await readFile("data/simp01b/adjudication.json", "utf8")).replace(/^\uFEFF/, ""));
assert.match(port, /^\d{4,5}$/);
const origin = "http://127.0.0.1:" + port;
const browser = await chromium.launch({ executablePath, headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const checkpoints = [];
const errors = [];
page.on("pageerror", err => errors.push(err.message));
const archiveResponses = [];
page.on("response", async response => {
  if (response.url() === origin + "/api/v1/graphrag/experimental/archive") {
    const status = response.status();
    const detail = status >= 400 ? (await response.json().catch(() => null))?.detail : undefined;
    archiveResponses.push({ status, detail });
  }
});
try {
  await page.goto(origin + "/graphrag");
  const composer = page.getByRole("textbox", { name: "Câu hỏi" });
  const send = page.getByRole("button", { name: "Gửi", exact: true });
  async function submit(caseId, question) {
    await composer.fill(question);
    const waiting = page.waitForResponse(r => r.url() === origin + "/api/v1/graphrag/query");
    await send.click({ timeout: 10000 });
    const response = await waiting;
    assert.equal(response.status(), 200);
    const body = await response.json();
    const turn = page.locator(".rag-turn").last();
    await turn.locator(".rag-answer").waitFor();
    const rendered = await turn.locator(".rag-answer").innerText();
    assert.ok(rendered.includes(body.response.answer.split("\n")[0].split(" [E")[0]));
    checkpoints.push({
      case: caseId, rendered, status: body.status, scope: body.context.selected_scope,
      sources_sent: response.request().postDataJSON().source_ids,
      time_sent: response.request().postDataJSON().time ?? null,
      graph: { events: body.graph.events.length, entities: body.graph.entities.length,
        relationships: body.graph.relationships.length },
    });
    return { body, turn };
  }
  const pageResult = await submit("U43", corpus.find(r => r.case_id === "U43").workspace_request.question);
  assert.equal(pageResult.body.status, "PARTIAL");
  await pageResult.turn.getByText("Truy xuất một phần", { exact: true }).waitFor();
  const event = pageResult.body.response.citations.find(c => c.reference.kind === "events");
  await pageResult.turn.getByRole("button", { name: "[" + event.code + "]", exact: true }).first().click();
  const drawer = page.getByRole("dialog", { name: "Bằng chứng" });
  await drawer.waitFor();
  const archiveRequest = page.waitForResponse(r => r.url() === origin + "/api/v1/graphrag/experimental/archive",
    { timeout: 5000 }).catch(() => null);
  await drawer.getByRole("button", { name: "Xem chi tiết sự kiện" }).click();
  const archive = await archiveRequest;
  // Opening the Inspector can defer archive fetch until a details tab is selected.
  checkpoints.at(-1).archiveOnOpen = archive?.status() ?? null;
  checkpoints.at(-1).inspectorVisible = (await page.getByRole("dialog").count()) >= 2;
  assert.ok(checkpoints.at(-1).inspectorVisible);
  await page.reload();

  const paths = await submit("H02", registered.panel.H02.question);
  const edge = paths.body.response.citations.find(c => c.reference.kind === "relationships");
  if (edge) {
    await paths.turn.getByRole("button", { name: "[" + edge.code + "]", exact: true }).first().click();
    await drawer.getByRole("tab", { name: "Đồ thị", exact: true }).click();
    await drawer.locator("canvas").first().waitFor();
    checkpoints.at(-1).graphSummary = await drawer.getByText(/node · .* cạnh đã truy xuất/).innerText();
  }
  await page.reload();

  const corr = await submit("U26", registered.panel.U26.question);
  const pair = corr.body.response.citations.find(c => c.reference.kind === "correlations");
  if (pair) {
    await corr.turn.getByRole("button", { name: "[" + pair.code + "]", exact: true }).first().click();
    await drawer.getByText("EC.03-O", { exact: true }).first().waitFor();
    checkpoints.at(-1).pairVisible = true;
    checkpoints.at(-1).pairGraphJumpVisible = await drawer.getByRole("button", { name: "Xem trên đồ thị" }).count() > 0;
  }
  assert.deepEqual(errors, []);
} finally {
  await writeFile("data/" + artifact, JSON.stringify({ checkpoints, archiveResponses, errors }, null, 2), "utf8");
  await browser.close();
}
