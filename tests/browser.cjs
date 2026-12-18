// Opt-in end-to-end checks. Run after generating the demo. No network beyond loopback.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { pathToFileURL } = require("node:url");
const fs = require("node:fs");
const path = require("node:path");
const demoURL = pathToFileURL(path.resolve("reports/tradedesk-demo/index.html")).href;
const privateURL = pathToFileURL(path.resolve("reports/tradedesk/index.html")).href;
const errors = [];
const check = (v, message) => assert.ok(v, message);
async function visit(browser, width, url) {
  const page = await browser.newPage({ viewport: { width, height: 880 }, acceptDownloads: true });
  page.setDefaultTimeout(4300);
  page.on("pageerror", (err) => errors.push(err.message));
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text().slice(0, 160));
  });
  await page.route("**/*", async (route) => {
    const request = new URL(route.request().url());
    if (request.protocol === "file:" || request.hostname === "127.0.0.1") return route.continue();
    errors.push("Unexpected network request: " + request.host);
    return route.abort();
  });
  await page.goto(url);
  await page.locator("h1").waitFor();
  return page;
}
async function bounds(page, tag) {
  const stats = await page.evaluate(() => {
    const overlaps = [];
    for (const cell of document.querySelectorAll(".stocks td,.stocks th,.ideas td, .btn,.filters button")) {
      if (!cell.clientWidth || cell.classList.contains("name")) continue;
      if (cell.scrollWidth > cell.clientWidth + 2)
        overlaps.push([cell.textContent, cell.clientWidth, cell.scrollWidth]);
    }
    return [document.documentElement.scrollWidth - document.body.clientWidth, overlaps];
  });
  assert.deepEqual(stats, [0, []], tag + " overflow: " + JSON.stringify(stats));
}
async function download(page, expected, suffix, mode = "demo") {
  const [dl] = await Promise.all([page.waitForEvent("download"), page.locator("[data-export]").click()]);
  check(dl.suggestedFilename().endsWith(suffix), "File extension mismatch");
  check(dl.suggestedFilename().startsWith(mode + "-"), "Export mode missing");
  const content = fs.readFileSync(await dl.path(), "utf8");
  check(content.includes(expected), "Wrong download contents");
  if (suffix === ".csv") {
    check(content.startsWith('"mode",'), "Missing CSV mode column");
    check(content.includes('"' + mode + '",'), "Wrong CSV mode");
  }
  return content;
}
async function anchor(page, key) {
  await page.locator('nav [href="#' + key + '"]').click();
  await page.locator('nav [href="#' + key + '"][aria-current]').waitFor();
}
async function demoChecks(browser, width, url) {
  const page = await visit(browser, width, url);
  const title = () => page.locator("h1").innerText();
  const rows = page.locator("#rank-table tbody tr");
  assert.equal(await title(), "Morning brief");
  assert.equal(await rows.count(), 20);
  await bounds(page, "brief " + width);
  await page.locator("[data-more]").click();
  assert.equal(await rows.count(), 34);
  check(await rows.nth(20).locator(".ticker:focus").count(), "More should focus the first additional result");
  await page.keyboard.press("/");
  assert.equal(await page.locator(":focus").getAttribute("id"), "search");
  await page.keyboard.type("northvale");
  assert.equal(await rows.count(), 1);
  await page.locator(".star").click();
  assert.equal(await page.locator(":focus").getAttribute("data-star"), "NVLE");
  await page.reload();
  await page.locator('[data-filter="saved"]').click();
  assert.equal(await rows.count(), 1);
  await page.locator(".ticker").click();
  await page.getByRole("dialog").waitFor();
  assert.equal(await page.locator("#dialog-title").innerText(), "NVLE");
  check(
    (await page.locator("dialog").innerText()).includes("Maximum starting weight"),
    "Missing stock rationale",
  );
  await page.locator("dialog .plot").focus();
  await page.keyboard.press("ArrowRight");
  check(await page.locator("dialog .chart-tip").isVisible(), "Chart cannot be inspected via keyboard");
  await page.keyboard.press("Escape");
  check(!(await page.locator("dialog").isVisible()), "Escape did not close");
  await page.locator('[data-filter="excluded"]').click();
  assert.equal(await rows.count(), 2);
  await page.locator('[data-filter="setups"]').click();
  await bounds(page, "setups " + width);
  check((await rows.count()) <= 20 && (await rows.count()) > 0, "Missing setups");
  await rows.first().locator(".ticker").click();
  check(await page.locator(".setup-detail").isVisible(), "Setup reference missing");
  await page.locator("dialog [data-dismiss]").click();
  await page.locator('[data-filter="all"]').click();
  await page.locator('[data-sort="price"]:visible').first().click();
  const prices = await page
    .locator(".stocks tbody tr td:nth-child(4)")
    .evaluateAll((cells) => cells.map((el) => Number(el.firstChild.textContent.replace(/[$,]/g, ""))));
  check(prices[0] >= prices.at(-1), "Price sort failed");
  await page.locator('[data-proof="0"]').click();
  check(!(await page.locator("dialog").innerText()).includes("102.102"), "Future data in the decision step");
  await page.locator('[data-proof="1"]').click();
  check((await page.locator("dialog").innerText()).includes("16.182"), "Fill comparison missing");
  await page.locator('[data-proof="2"]').click();
  check((await page.locator("dialog").innerText()).includes("One fill per path"), "Retry proof missing");
  await page.keyboard.press("Escape");
  await page.locator(".banner [data-jump]").click();
  if (await page.locator('[data-sort="rank"]').isVisible()) await page.locator('[data-sort="rank"]').click();
  const dateIndex = await page.locator("#session").inputValue();
  const currentDate = await page.locator("#session option:checked").innerText();
  check(currentDate.includes("Nov 30"), "Entry date incorrect");
  await page.locator("#search").fill("NVLE");
  assert.equal(await page.locator(".stocks .chip").innerText(), "Buy");
  await page.locator('[data-step="1"]').click();
  assert.equal(await page.locator(":focus").getAttribute("data-step"), "1");
  assert.equal(await page.locator(".stocks .chip").innerText(), "Hold");
  await page.locator('[data-step="-1"]').click();
  assert.equal(await page.locator("#session").inputValue(), dateIndex);
  const beforeSale = await page
    .locator("#session option")
    .evaluateAll((elements) => elements.find((e) => e.textContent.includes("Oct 27")).value);
  await page.selectOption("#session", beforeSale);
  assert.equal(await page.locator(":focus").getAttribute("id"), "session");
  assert.equal(await page.locator(".stocks .chip").innerText(), "Sell");
  await page.locator("[data-latest]").click();
  await page.locator("#search").clear();
  await download(page, "Short-term watchlist", ".md");
  await anchor(page, "portfolio");
  await page.locator('[data-period="5"]').click();
  check((await page.locator(".pills [aria-pressed=true]").innerText()).includes("1W"), "Range selection");
  await bounds(page, "portfolio " + width);
  await download(page, "paper_equity", ".csv");
  await anchor(page, "research");
  await page.locator(".skip").focus();
  await page.keyboard.press("Enter");
  assert.equal(await page.locator(":focus").getAttribute("id"), "main");
  assert.equal(await title(), "Research");
  await page.selectOption("#trial-sort", "growth");
  await bounds(page, "research " + width);
  await page.locator(".tablelink").first().click();
  check((await page.locator("dialog").innerText()).includes("Simulation"), "Expected simulation");
  await page.keyboard.press("Escape");
  await download(page, "double_cost_return", ".csv");
  await anchor(page, "activity");
  await page.selectOption("#activity-type", "Fill");
  check((await page.locator(".record").count()) >= 15, "Missing fill history");
  await bounds(page, "activity " + width);
  await download(page, "Bought", ".csv");
  await page.locator(".record").first().click();
  await page.getByRole("heading", { name: "Morning brief" }).waitFor();
  await page.locator("#about").click();
  await page.locator('dialog [data-info="strategy"]').click();
  check((await page.locator("dialog").innerText()).includes("20"), "Rules unavailable");
  await page.close();
  console.log("OK demo", width, new URL(url).protocol);
}
async function privateChecks(browser, url) {
  const page = await visit(browser, 1280, url);
  check(!(await page.locator("body").innerText()).includes("Fictional demo"), "Mode crossed");
  await page.fill("#search", "NVDA");
  await page.locator(".ticker").first().click();
  await page.getByRole("dialog").waitFor();
  check((await page.locator("dialog").innerText()).includes("NVDA"), "Company lookup failed");
  await page.keyboard.press("Escape");
  await anchor(page, "research");
  await page.selectOption("#group", "new");
  check((await page.locator(".tablelink").count()) > 0, "No completed trials");
  await download(page, "double_cost_return", ".csv", "paper");
  await page.selectOption("#group", "incomplete");
  check((await page.locator(".tablelink").count()) > 0, "No failed attempts");
  for (const link of await page.locator(".tablelink").all()) {
    await link.click();
    check(!/null|undefined/.test(await page.locator("dialog").innerText()), "Undefined research outcome");
    await page.keyboard.press("Escape");
  }
  await page.locator('[data-info="queue"]').click();
  check((await page.locator("dialog").innerText()).includes("Upcoming tests"), "No queue details");
  await page.close();
  console.log("OK private archive");
}
async function expirationChecks(browser, fail) {
  // A disposable copy of the fictional entry day exercises the private presentation.
  const template = fs.readFileSync("reports/tradedesk-demo/index.html", "utf8");
  const fragment = template.match(/<script id="state" type="application\/json">([\s\S]*?)<\/script>/)[1];
  const model = JSON.parse(fragment);
  const day = model.days.find((d) => d.orders.length);
  const start = Date.parse(day.date + "T21:00:00Z");
  Object.assign(model, {
    mode: "paper",
    token: "fixture",
    canRefresh: true,
    stale: false,
    days: [day],
    expected: day.date,
    freshUntil: new Date(start + 30000).toISOString(),
  });
  const page = await browser.newPage({ acceptDownloads: true });
  page.setDefaultTimeout(3000);
  page.on("pageerror", (err) => errors.push(err.message));
  await page.clock.install({ time: new Date(start) });
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") return route.abort();
    if (url.pathname === "/")
      return route.fulfill({
        contentType: "text/html",
        body: template.replace(fragment, () => JSON.stringify(model)),
      });
    return route.fulfill({ status: 409, json: { error: "Contradictory prices" } });
  });
  await page.goto("http://127.0.0.1:9417/");
  await page.fill("#search", day.orders[0].symbol);
  assert.equal(await page.locator(".stocks .chip").innerText(), "Buy");
  if (fail) {
    await page.locator("[data-api=refresh]").click();
    await page.getByText("Update on hold", { exact: true }).waitFor();
  } else {
    await page.locator(".stocks .ticker").click();
    await page.clock.fastForward(31000);
    check(
      !(await page.locator("dialog").isVisible()) ||
        !(await page.locator("dialog").innerText()).includes("Paper entry"),
      "Expired modal reservation",
    );
    await page.keyboard.press("Escape");
    await page.getByText("Delayed data", { exact: true }).waitFor();
  }
  assert.equal(await page.locator(".stocks .chip").innerText(), "Review");
  check(!(await page.locator("body").innerText()).includes("simulated buys queued"), "Stale count");
  const brief = await download(page, "Historical snapshot", ".md", "paper");
  check(!brief.includes("| Buy |"), "Active rating in an expired brief");
  await page.locator(".stocks .ticker").click();
  check(!(await page.locator("dialog").innerText()).includes("Paper entry"), "Expired ticket");
  await page.keyboard.press("Escape");
  await anchor(page, "portfolio");
  assert.equal(await page.getByText(/^Orders for /).count(), 0);
  await anchor(page, "activity");
  check(!(await page.locator("body").innerText()).includes("Paper buy queued"), "Expired activity");
  await page.close();
  console.log("OK", fail ? "Failed refresh" : "Open-tab expiry");
}
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_BIN || undefined,
    headless: true,
  });
  try {
    await expirationChecks(browser, false);
    await expirationChecks(browser, true);
    for (const width of [1280, 390, 320]) await demoChecks(browser, width, demoURL);
    if (process.argv.includes("--private")) await privateChecks(browser, privateURL);
    if (process.env.TRADEDESK_DEMO_URL) await demoChecks(browser, 1024, process.env.TRADEDESK_DEMO_URL);
    for (const width of [
      320, 360, 386, 430, 490, 491, 530, 640, 651, 740, 820, 825, 925, 926, 980, 1040, 1081, 1120, 1200, 1366,
      1512,
    ]) {
      const page = await visit(browser, width, demoURL);
      await bounds(page, "compact " + width);
      await page.locator('[data-filter="setups"]').click();
      await bounds(page, "setups " + width);
      await page.close();
    }
    assert.deepEqual(errors, []);
    console.log("OK responsive range and network isolation");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
