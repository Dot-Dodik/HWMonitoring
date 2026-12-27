const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const origin = "http://127.0.0.1:8080";
const prefix = "chrome-fleet-";

function devtools(chrome) {
  let buffer = "";
  let sequence = 0;
  const pending = new Map();
  const fail = () => {
    for (const { reject } of pending.values()) reject(Error("Chrome DevTools pipe closed"));
    pending.clear();
  };
  chrome.once("error", fail);
  chrome.once("exit", fail);
  chrome.stdio[3].on("error", fail);
  chrome.stdio[4].setEncoding("utf8");
  chrome.stdio[4].on("data", chunk => {
    buffer += chunk;
    for (let end; (end = buffer.indexOf("\0")) >= 0;) {
      const message = JSON.parse(buffer.slice(0, end));
      buffer = buffer.slice(end + 1);
      const request = pending.get(message.id);
      if (!request) continue;
      pending.delete(message.id);
      if (message.error) request.reject(Error("DevTools command failed: " + request.method));
      else request.resolve(message.result);
    }
  });
  return (method, params = {}, sessionId) => new Promise((resolve, reject) => {
    const id = ++sequence;
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(Error("DevTools command timed out: " + method));
    }, 60000);
    pending.set(id, {
      method,
      resolve: value => { clearTimeout(timer); resolve(value); },
      reject: error => { clearTimeout(timer); reject(error); },
    });
    chrome.stdio[3].write(JSON.stringify({ id, method, params, sessionId }) + "\0");
  });
}

async function measureFleet(secret, prefix) {
  const el = id => document.getElementById(id);
  const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
  const wait = async (predicate, reason) => {
    const deadline = performance.now() + 10000;
    while (!predicate()) {
      if (performance.now() >= deadline) throw Error(reason);
      await new Promise(resolve => setTimeout(resolve, 10));
    }
  };
  const host = i => prefix + String(i).padStart(5, "0");
  const firstName = () => el("matrixRows").rows[0]?.cells[1]?.textContent.trim();
  const timings = {
    page: { api: [], render: [], end_to_end: [] },
    filter: { api: [], render: [], end_to_end: [] },
  };

  await wait(() => el("signin")?.onsubmit && el("hostQ")?.oninput, "page was not ready");
  el("key").value = secret;
  el("signin").dispatchEvent(new Event("submit", { cancelable:true }));
  await wait(() => !el("panel").hidden, "viewer sign-in failed");
  el("key").value = "";
  el("goHosts").click();
  const setQuery = value => {
    el("hostQ").value = value;
    el("hostQ").dispatchEvent(new Event("input"));
  };
  const findResponse = (q, page, started) => performance.getEntriesByType("resource").find(entry => {
    const url = new URL(entry.name);
    return entry.startTime >= started && url.pathname === "/api/hosts" &&
      url.searchParams.get("q") === q && Number(url.searchParams.get("page")) === page;
  });
  const opened = performance.now();
  setQuery(prefix);
  await wait(() => !el("hostMatrix").hidden && firstName() === host(0) &&
    findResponse(prefix, 0, opened), "first fleet page missing");

  const sample = async (kind, q, page, first, count, action) => {
    performance.clearResourceTimings();
    const started = performance.now();
    action();
    const rows = el("matrixRows").rows;
    await wait(() => el("hostPage").textContent === "Page " + (page + 1) &&
      rows.length === count && firstName() === host(first), "unexpected fleet rows");
    await frame();
    await frame();
    const rendered = performance.now();
    const resource = findResponse(q, page, started);
    if (!resource || resource.responseEnd <= 0) throw Error("fleet response timing missing");
    // Check every row, not only the first. Rendering time is captured before assertions.
    for (const [index, row] of Array.from(rows).entries()) {
      const n = first + index;
      const active = n < 5000 ? 10 : 30;
      const texts = Array.from(row.cells, cell => cell.textContent.trim());
      if (row.getBoundingClientRect().height <= 0 || texts[1] !== host(n) ||
          texts[2] !== "chrome-fleet" || texts.slice(3).join(",") !==
            [active * 2 / 5, active / 5, active / 5, active / 5, active].join(",")) {
        throw Error("fleet row did not render");
      }
    }
    timings[kind].api.push(resource.responseEnd - resource.startTime);
    timings[kind].render.push(rendered - resource.responseEnd);
    timings[kind].end_to_end.push(rendered - started);
  };

  for (let page = 1; page <= 6; page++) {
    await sample("page", prefix, page, page * 50, 50, () => el("hostNext").click());
  }
  const dense = prefix + "05";
  await sample("filter", dense, 0, 5000, 50, () => setQuery(dense));
  for (let page = 1; page <= 6; page++) {
    await sample("page", dense, page, 5000 + page * 50, 50, () => el("hostNext").click());
  }
  await sample("filter", prefix, 0, 0, 50, () => setQuery(prefix));
  for (let round = 0; round < 5; round++) {
    const exact = round % 2 === 0 ? 9999 : 4999;
    await sample("filter", host(exact), 0, exact, 1, () => setQuery(host(exact)));
    if (!el("hostNext").disabled || !el("hostPrev").disabled) throw Error("one-result pagination");
    await sample("filter", prefix, 0, 0, 50, () => setQuery(prefix));
  }
  return timings;
}

async function main() {
  assert.equal(process.env.GITHUB_ACTIONS, "true", "GitHub-hosted Compose fixture only");
  assert.equal(process.env.RUNNER_ENVIRONMENT, "github-hosted", "disposable hosted runner required");
  assert.equal(process.env.TEST_PULL, "1", "disposable Compose profile required");
  const token = process.env.VIEWER_TOKEN;
  assert.ok(token, "synthetic viewer token required");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "hwmon-fleet-chrome-"));
  const chrome = spawn("google-chrome", [
    "--headless", "--disable-gpu", "--disable-dev-shm-usage", "--no-first-run",
    "--disable-background-networking", "--disable-component-update", "--disable-sync",
    "--disable-default-apps", "--no-proxy-server",
    "--host-resolver-rules=EXCLUDE 127.0.0.1, MAP * ~NOTFOUND",
    "--remote-debugging-pipe", "--user-data-dir=" + dir, "--window-size=1440,900",
  ], { stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"] });
  try {
    const send = devtools(chrome);
    const { targetId } = await send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
    await send("Page.enable", {}, sessionId);
    await send("Page.bringToFront", {}, sessionId);
    const navigation = await send("Page.navigate", { url: origin }, sessionId);
    if (navigation.errorText) {
      const code = /^net::ERR_[A-Z0-9_]+$/.test(navigation.errorText) ?
        " (" + navigation.errorText + ")" : "";
      throw Error("Chrome could not navigate to Compose loopback" + code);
    }
    for (let i = 0; ; i++) {
      const ready = await send("Runtime.evaluate", {
        expression: "location.origin === 'http://127.0.0.1:8080' && document.readyState === 'complete'",
        returnByValue: true,
      }, sessionId);
      if (ready.result?.value) break;
      if (i >= 200) throw Error("Compose page did not open");
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    const outcome = await send("Runtime.evaluate", {
      expression: "(" + measureFleet.toString() + ")(" + JSON.stringify(token) + "," +
        JSON.stringify(prefix) + ")",
      awaitPromise: true,
      returnByValue: true,
    }, sessionId);
    if (outcome.exceptionDetails) {
      const errors = [
        "page was not ready", "viewer sign-in failed", "first fleet page missing",
        "unexpected fleet rows", "fleet row did not render", "fleet response timing missing",
        "one-result pagination",
      ];
      const reported = outcome.exceptionDetails.exception?.description?.split("\n")[0];
      const reason = errors.find(value => reported === "Error: " + value);
      throw Error("Chrome fleet probe failed" + (reason ? ": " + reason : ""));
    }
    for (const kind of ["page", "filter"]) {
      const budgets = { api: kind === "page" ? 1500 : 1000, render: 1000 };
      for (const stage of ["api", "render", "end_to_end"]) {
        const values = outcome.result.value[kind][stage];
        assert.equal(values.length, 12);
        assert.ok(values.every(value => Number.isFinite(value) && value >= 0));
        const sorted = [...values].sort((a,b) => a-b);
        const p95 = sorted[Math.ceil(sorted.length * .95) - 1];
        console.log("Chrome fleet " + JSON.stringify({
          hosts: 10000, services: 200000, kind, stage, observations: values.length,
          p95_ms: Number(p95.toFixed(1)), max_ms: Number(sorted.at(-1).toFixed(1)),
          budget_ms: budgets[stage] ?? null,
        }));
        if (budgets[stage]) assert.ok(p95 <= budgets[stage], kind + " " + stage + " exceeded budget");
      }
    }
    console.log("PASS Chromium 200k service fleet, row counts, mixed states, API and render budgets");
  } finally {
    if (chrome.pid && chrome.exitCode === null && chrome.signalCode === null) {
      const exited = new Promise(resolve => chrome.once("exit", resolve));
      chrome.kill("SIGKILL");
      await exited;
    }
    fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
  }
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
