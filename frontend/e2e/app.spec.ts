import { expect, type Page, test } from "@playwright/test";

const SHOTS = process.env.CODESENSE_E2E_SHOTS;

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: false });
}

/** Import (or reuse) the bundled demo repository and wait until it is indexed. */
async function demoRepo(page: Page): Promise<string> {
  const res = await page.request.post("/api/repositories/import/sample");
  expect(res.ok()).toBeTruthy();
  const repo = await res.json();
  await expect.poll(async () => (await (await page.request.get(`/api/repositories/${repo.id}`)).json()).status, { timeout: 180_000 }).toBe("ready");
  return repo.id;
}

test.describe.configure({ mode: "serial" });
let repoId = "";

test("dashboard and repositories", async ({ page }) => {
  repoId = await demoRepo(page);
  await page.goto("/");
  await expect(page.getByText("CodeSense", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.getByText("Graph relationships")).toBeVisible();
  await shot(page, "01-dashboard");
  await page.getByRole("link", { name: "Repositories" }).first().click();
  await expect(page.getByRole("link", { name: /demo_shop/ })).toBeVisible();
  await expect(page.getByText("ready").first()).toBeVisible();
  await shot(page, "02-repositories");
});

test("repository overview and code explorer with citation deep link", async ({ page }) => {
  await page.goto(`/repos/${repoId}`);
  await expect(page.getByText("Architecture overview")).toBeVisible();
  await expect(page.getByText("Language distribution")).toBeVisible();
  await shot(page, "03-overview");
  await page.goto(`/repos/${repoId}/files?path=backend%2Fapp%2Fsecurity%2Ftokens.py&line=19&end=27`);
  await expect(page.locator(".monaco-editor")).toBeVisible();
  await expect(page.locator(".view-lines")).toContainText("def decode_token");
  await expect(page.getByText("line 19–27")).toBeVisible();
  await page.getByRole("button", { name: /create_token/ }).first().click();
  await expect(page).toHaveURL(/line=14/);
  await shot(page, "04-files");
});

test("graph explorer renders and expands", async ({ page }) => {
  await page.goto(`/repos/${repoId}/graph?view=calls`);
  await expect(page.getByTestId("graph-canvas")).toBeVisible();
  await expect(page.getByText(/\d+ nodes · \d+ edges/)).toBeVisible();
  await page.getByLabel("Search symbols").first().fill("validate_token");
  await page.getByRole("button", { name: /^validate_token/ }).first().click();
  await expect(page.getByText("Upstream chain")).toBeVisible();
  await expect(page.getByText(/incoming \(\d+\)/)).toBeVisible();
  await shot(page, "05-graph");
});

test("impact analysis report", async ({ page }) => {
  await page.goto(`/repos/${repoId}/impact`);
  await page.getByLabel("Search symbols").fill("validate_token");
  await page.getByRole("button", { name: /^validate_token/ }).first().click();
  await expect(page.getByText(/(low|medium|high|critical) risk/i)).toBeVisible();
  await expect(page.getByText("GET /api/users/{user_id}").first()).toBeVisible();
  await expect(page.getByText("test_validate_token_roundtrip").first()).toBeVisible();
  await shot(page, "06-impact");
});

test("execution flow trace", async ({ page }) => {
  await page.goto(`/repos/${repoId}/flow`);
  await page.getByRole("button", { name: "login", exact: true }).click();
  await page.getByRole("button", { name: /POST \/api\/login/ }).click();
  await expect(page.getByText("UserRepository.find_by_username").first()).toBeVisible();
  await expect(page.getByText(/\d+ steps/)).toBeVisible();
  await shot(page, "07-flow");
});

test("chat renders streamed answer with verified citations", async ({ page }) => {
  // The LLM stream is replayed so the UI test is deterministic; retrieval/LLM are covered by backend tests.
  const sse = [
    ["session", { session_id: "e2e-session" }],
    ["meta", { strategy: { intent: "callers", rationale: "Relationship question", weights: { vector: 0.6, keyword: 1, graph: 1.6 }, graph_direction: "in", graph_depth: 2, graph_edges: ["CALLS"], entities: ["validate_token"] }, mode: "hybrid", timings_ms: { total: 120 }, provider: "ollama", model: "qwen2.5:3b",
      sources: [{ marker: "S1", file_path: "backend/app/main.py", start_line: 20, end_line: 28, symbol: "get_user", excerpt: "def get_user(...)" }],
      facts: [{ marker: "F1", source: "get_user", target: "validate_token", type: "CALLS", resolution: "exact", file_path: "backend/app/main.py", line: 23 }] }],
    ["token", { text: "`validate_token` is called by `get_user` " }],
    ["token", { text: "[S1][F1]." }],
    ["done", { answer: "`validate_token` is called by `get_user` [S1][F1].", session_id: "e2e-session",
      citations: [{ marker: "S1", kind: "source", file_path: "backend/app/main.py", start_line: 20, end_line: 28, symbol: "get_user", excerpt: "def get_user(...)" },
                  { marker: "F1", kind: "graph_fact", source: "get_user", target: "validate_token", type: "CALLS", resolution: "exact" }],
      validation: { valid_markers: ["S1", "F1"], invalid_markers: [], citation_coverage: 1, unknown_paths: [], unverified_symbols: [], declared_insufficient: false, sources_available: 1, facts_available: 1, inferred_statements: 0, speculative_statements: 0, mismatched_citations: [], suspect_markers: [], status: "ok" } }],
  ].map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
  await page.route("**/api/repositories/*/chat", (route) => route.fulfill({ status: 200, headers: { "content-type": "text/event-stream" }, body: sse }));
  const done = JSON.parse(sse.split("event: done\ndata: ")[1]);
  await page.route("**/api/repositories/*/chat/sessions/e2e-session", (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({
    id: "e2e-session", title: "What calls validate_token?", messages: [
      { id: "m1", role: "user", content: "What calls validate_token?", citations: [], meta: {}, created_at: new Date().toISOString() },
      { id: "m2", role: "assistant", content: done.answer, citations: done.citations, meta: { validation: done.validation, strategy: { intent: "callers", rationale: "", weights: {}, graph_edges: [] } }, created_at: new Date().toISOString() },
    ] }) }));
  await page.goto(`/repos/${repoId}/chat`);
  await page.getByLabel("Chat message").fill("What calls validate_token?");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("citations verified")).toBeVisible();
  await expect(page.getByText("backend/app/main.py:20-28")).toBeVisible();
  await page.getByRole("button", { name: "S1", exact: true }).first().click();
  await expect(page).toHaveURL(/files\?path=backend%2Fapp%2Fmain\.py&line=20/);
});

test("settings: custom API key flow requires consent", async ({ page }) => {
  await page.goto("/settings/models");
  await expect(page.getByRole("heading", { name: /Google Gemini/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /OpenAI-compatible/ })).toBeVisible();
  const gemini = page.locator("div.rounded-lg").filter({ has: page.getByRole("heading", { name: /Google Gemini/ }) });
  await expect(gemini.getByRole("button", { name: "Use for chat" })).toBeDisabled();
  await gemini.getByPlaceholder("AIza…").fill("AIza-not-a-real-key");
  await gemini.getByRole("button", { name: /Test key/ }).click();
  await expect(page.getByText(/Google Gemini: .*(authentication|error|API key|reach|Connect)/i).first()).toBeVisible({ timeout: 30_000 });
  await shot(page, "08-settings");
});

test("evaluation lab runs real retrieval metrics", async ({ page }) => {
  test.setTimeout(300_000);
  await page.goto(`/repos/${repoId}/eval`);
  await expect(page.getByText("Where is authentication implemented?")).toBeVisible();
  await page.getByRole("button", { name: "Run evaluation" }).click();
  await expect(page.getByText("Recall@K", { exact: true })).toBeVisible({ timeout: 240_000 });
  await expect(page.getByRole("columnheader", { name: "Hybrid GraphRAG" })).toBeVisible();
  await page.getByRole("button", { name: "Compute" }).click();
  await expect(page.getByText("Relationship recall")).toBeVisible();
  await shot(page, "09-eval");
});
