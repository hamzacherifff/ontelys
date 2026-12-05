// Capture README screenshots from a running stack: node scripts/screenshots.mjs http://localhost:3078
import { chromium } from "@playwright/test";

const base = process.argv[2] ?? "http://localhost:3078";
const out = new URL("../../docs/screenshots/", import.meta.url);
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
const shot = async (name) => { await page.waitForTimeout(1200); await page.screenshot({ path: new URL(`${name}.png`, out).pathname.replace(/^\/([A-Z]:)/, "$1") }); };
const go = async (path) => { await page.goto(base + path); await page.waitForLoadState("networkidle"); };

await go("/"); await shot("01-executive-overview");
await go("/pipelines/"); await shot("02-pipelines");
await go("/ontology/?id=SUP-012"); await shot("03-ontology-entity");
await go("/graph/"); await shot("04-knowledge-graph");
await go("/risk/"); await shot("05-risk-center");
await go("/forecasting/"); await shot("06-forecasting");
await go("/simulator/?preset=sup012");
await page.getByRole("button", { name: /run simulation/i }).click();
await page.getByText("Mitigation helps in", { exact: true }).waitFor({ timeout: 60000 });
await shot("07-simulator");
await go("/optimization/"); await shot("08-optimization");
await go("/assistant/");
await page.getByRole("textbox").first().fill("What happens if SUP-012 is unavailable for 3 weeks?");
await page.keyboard.press("Enter");
await page.getByText(/grounded/i).first().waitFor({ timeout: 60000 });
await shot("09-assistant");
await go("/models/"); await shot("10-models");
await browser.close();
console.log("screenshots written");
