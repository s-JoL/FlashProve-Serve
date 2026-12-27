// node chrome.mjs [--json] [--runs N] [--shots FOLDER]    serves this folder as the README says, and clicks through the page in headless Chrome.
// Each time is taken twice: by the page, from the click to its last check, and from outside, from the click to the first frame that can show the
// verdict. CHROME names another binary.

import { spawn } from "node:child_process";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { cpus, release, tmpdir, type } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { STEPS } from "./js/check.mjs";
import { ACCIDENT, ATTACKS } from "./js/evidence.mjs";

const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const FLAGS = [
  "--headless=new", "--remote-debugging-pipe", "--no-first-run", "--no-default-browser-check", "--no-pings", "--no-proxy-server", "--disable-sync",
  "--disable-extensions", "--disable-background-networking", "--disable-component-update", "--use-mock-keychain", "--password-store=basic",
  "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1", "--window-size=1100,900", "--hide-scrollbars",
];
const option = (name) => (process.argv.includes(name) ? process.argv[process.argv.indexOf(name) + 1] : null);
const shots = option("--shots"), runs = +(option("--runs") ?? 20);
const spread = (list) => {
  const sorted = list.toSorted((a, b) => a - b), at = (share) => +sorted[Math.round(share * (sorted.length - 1))].toFixed(1);
  return { median: at(0.5), least: at(0), p90: at(0.9), most: at(1) };
};
const pause = (ms) => new Promise((done) => setTimeout(done, ms));

async function within(seconds, what, ready) {
  for (const end = Date.now() + 1000 * seconds; Date.now() < end; await pause(50)) if (await ready()) return;
  throw new Error(`${what} took over ${seconds} s`);
}

/** The browser's debugging protocol over two pipes: messages are JSON that end in a zero byte. */
function connect(browser) {
  const waiting = new Map(), events = [], [, , , out, into] = browser.stdio;
  let left = Buffer.alloc(0), last = 0;
  into.on("data", (piece) => {
    left = Buffer.concat([left, piece]);
    for (let end; (end = left.indexOf(0)) >= 0; left = left.subarray(end + 1)) {
      const message = JSON.parse(left.subarray(0, end));
      if (!message.id) events.push(message);
      else if (message.error) waiting.get(message.id)[1](new Error(message.error.message));
      else waiting.get(message.id)[0](message.result);
    }
  });
  const send = (method, params = {}, sessionId) => new Promise((...both) => {
    waiting.set(++last, both);
    out.write(`${JSON.stringify({ id: last, method, params, sessionId })}\0`);
  });
  return { send, events };
}

async function main() {
  const port = await new Promise((done) => {
    const probe = createServer().listen(0, "127.0.0.1", () => {
      const { port } = probe.address();
      probe.close(() => done(port));
    });
  });
  const origin = `http://127.0.0.1:${port}`, folder = await mkdtemp(join(tmpdir(), "fl2serve-chrome-"));
  // Chrome fetches many proof fragments at once. Older Python servers queue only five connections.
  const serve = `from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import sys
ThreadingHTTPServer.request_queue_size = 128
with ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), SimpleHTTPRequestHandler) as server:
    server.serve_forever()`;
  const server = spawn("python3", ["-c", serve, `${port}`], { cwd: fileURLToPath(new URL(".", import.meta.url)), stdio: "ignore" });
  const browser = spawn(CHROME, [...FLAGS, `--user-data-dir=${folder}`], { stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"] });
  const closed = new Promise((done) => browser.once("exit", done));
  const wrong = [], report = {};
  try {
    await within(10, "the server", () => fetch(origin).then((x) => x.ok, () => false));
    const { send, events } = connect(browser);
    const { targetId } = await send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
    const page = (method, params) => send(method, params, sessionId);
    const evaluate = async (expression) => {
      const { result, exceptionDetails } = await page("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
      if (exceptionDetails) throw new Error(exceptionDetails.exception?.description ?? exceptionDetails.text);
      return result.value;
    };
    for (const domain of ["Page", "Runtime", "Network", "Log"]) await page(`${domain}.enable`);
    report.browser = (await send("Browser.getVersion")).product;
    report.draft = JSON.parse(await readFile(new URL("data/case.json", import.meta.url), "utf8")).draft;
    const { draft } = report;
    const open = async () => {
      await page("Page.navigate", { url: `${origin}/bill.html` });
      await within(60, "loading", () => evaluate(`document.getElementById("verify")?.getAttribute("aria-disabled") === "false"`));
      await evaluate("window.ownWidth = innerWidth");
    };

    const shoot = async (name, { width, height = 900, dark = false }) => {
      if (!shots) return;
      await mkdir(shots, { recursive: true });
      await size({ width, height, dark });
      const { data } = await page("Page.captureScreenshot", { captureBeyondViewport: true, clip: { x: 0, y: 0, width, height: await evaluate("document.documentElement.scrollHeight"), scale: 1 } });
      await writeFile(join(shots, `${name}.png`), Buffer.from(data, "base64"));
      await size({});
    };
    const size = async ({ width, height, dark = false }) => {
      await page("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: dark ? "dark" : "light" }] });
      if (width) await page("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 2, mobile: width < 500 });
      else await page("Emulation.clearDeviceMetricsOverride");
      // The window changes some frames later, and a click must not land where the button was before.
      await within(10, "a new window size", () => evaluate(`new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(innerWidth === ${width ?? "window.ownWidth"}))))`));
    };
    const fits = async (what, width) => {
      await size({ width, height: 844 });
      const over = await evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth");
      if (over > 0) wrong.push(`${what}: the page is ${over} px wider than a window of ${width} px`);
      await size({});
    };

    // A real click, or the Enter key on the focused button.
    const press = async (id, key) => {
      await evaluate(`(() => {
        window.lastOutcome = undefined;
        window.clicked = false;
        const button = document.getElementById("${id}"), verdict = document.getElementById("verdict");
        button.scrollIntoView({ block: "center" });
        button.focus();
        window.seen = new Promise((done) => button.addEventListener("click", (event) => {
          window.clicked = true;
          new MutationObserver((_, observer) => {
            if (!document.getElementById("result").dataset.verdict) return;
            observer.disconnect();
            requestAnimationFrame(() => setTimeout(() => done(performance.now() - event.timeStamp)));
          }).observe(verdict, { childList: true });
        }, { once: true }));
      })()`);
      if (key) {
        for (const type of ["keyDown", "keyUp"]) await page("Input.dispatchKeyEvent", { type, key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: type === "keyDown" ? "\r" : undefined });
      } else {
        const spot = await evaluate(`(() => { const box = document.getElementById("${id}").getBoundingClientRect(); return {x: box.x + box.width / 2, y: box.y + box.height / 2}; })()`);
        for (const kind of ["mousePressed", "mouseReleased"]) await page("Input.dispatchMouseEvent", { type: kind, ...spot, button: "left", clickCount: 1 });
      }
      await within(5, `a click on ${id}`, () => evaluate("window.clicked"));
      await within(60, id, () => evaluate("window.lastOutcome !== undefined"));
      return evaluate(`window.seen.then((seen) => ({ seen, shown: document.getElementById("result").dataset.verdict, told: document.getElementById("result").textContent,
        rows: Array.from(document.querySelectorAll("#steps li"), (x) => x.className), ...window.lastOutcome, record: undefined, exported: undefined }))`);
    };
    const judge = (name, result, { fails = [], unsettled = [] }) => {
      const wanted = draft && !unsettled.length && !fails.includes("proof") ? [...fails, "proof"] : fails;
      const verdict = wanted.length ? "REJECTED" : unsettled.length ? "FAULT_OR_UNSETTLED" : "VERIFIED", having = (status) => result.steps.filter((x) => x.status === status).map((x) => x.id);
      const fine = result.shown === verdict && result.verdict === verdict && `${having("failed")}` === `${wanted}` && `${having("unsettled")}` === `${unsettled}` && `${result.rows}` === `${result.steps.map((x) => x.status)}`;
      if (!fine) wrong.push(`${name}: ${result.shown}, failed: ${having("failed")}, unsettled: ${having("unsettled")}`);
      return { verdict: result.shown, failed: having("failed"), unsettled: having("unsettled"), ms: +result.ms.toFixed(1) };
    };

    // What a visitor meets: a page just loaded, and its first click.
    const firsts = [], loads = [];
    for (let i = 0; i < runs; i++) {
      await open();
      loads.push(await evaluate(`performance.getEntriesByName("ready")[0].startTime`));
      firsts.push(await press("verify"));
      judge(`first click ${i + 1}`, firsts[i], {});
    }

    await open();
    await fits("start", 390);
    await shoot("start", { width: 1100 });
    const all = { honest: judge("honest", await press("verify"), {}) };
    await shoot("honest", { width: 1100 });
    await shoot("honest-dark", { width: 1100, dark: true });
    await shoot("honest-phone", { width: 390, height: 844 });
    await fits("honest", 390);
    await fits("honest", 320);
    for (const [name, way] of [...Object.entries(ATTACKS), ["lost_proof", ACCIDENT]]) {
      all[name] = judge(name, await press(`way-${name}`), way);
      await fits(name, 390);
      await shoot(name, { width: 1100 });
      await shoot(`${name}-phone-dark`, { width: 390, height: 844, dark: true });
    }
    all.keyboard = judge("keyboard", await press("verify", "Enter"), {});
    report.verdicts = all;

    const told = (list) => ({
      runs, all_checks_ms: spread(list.map((x) => x.ms)), verdict_on_screen_ms: spread(list.map((x) => x.seen)),
      steps_ms: Object.fromEntries(STEPS.map(([id], i) => [id, { begins: spread(list.map((x) => x.steps[i].start)).median, takes: spread(list.map((x) => x.steps[i].ms)) }])),
    });
    const times = [];
    for (let i = 0; i < runs; i++) times.push(await press("verify"));
    times.forEach((x, i) => judge(`honest run ${i + 1}`, x, {}));
    report.measured = {
      loading_ms: spread(loads), first_click_after_loading: told(firsts), later_clicks: told(times),
    };

    for (const { method, params } of events) {
      if (method === "Runtime.exceptionThrown") wrong.push(`page error: ${params.exceptionDetails.exception?.description}`);
      if (method === "Log.entryAdded" && params.entry.level === "error") wrong.push(`page log: ${params.entry.text}`);
      if (method === "Network.requestWillBeSent" && !params.request.url.startsWith(origin) && !params.request.url.startsWith("data:")) wrong.push(`request to ${params.request.url}`);
    }
    send("Browser.close").catch(() => {});
    await Promise.race([closed, pause(5000)]);
  } finally {
    browser.kill("SIGKILL");
    server.kill();
    await rm(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  }
  const result = { ok: !wrong.length, wrong, utc: new Date().toISOString(), machine: `${cpus()[0].model}, ${type()} ${release()}`, ...report };
  if (process.argv.includes("--json")) {
    console.log(JSON.stringify(result, null, 1));
  } else {
    const { loading_ms, ...clicks } = report.measured;
    if (report.draft) console.log(report.draft);
    for (const [name, { verdict, failed, unsettled, ms }] of Object.entries(report.verdicts)) console.log(`${name.padEnd(11)}${verdict} in ${ms} ms  ${[...failed, ...unsettled].join(", ")}`);
    console.log(`${report.browser}, ${result.machine}\nloading: median ${loading_ms.median} ms`);
    for (const [name, { all_checks_ms: t, verdict_on_screen_ms: s, steps_ms }] of Object.entries(clicks)) {
      console.log(`${name}, ${runs} runs: median ${t.median} ms, from ${t.least} to ${t.most}; on screen after ${s.median}, from ${s.least} to ${s.most}`);
      for (const [id, { begins, takes }] of Object.entries(steps_ms)) console.log(`  ${id.padEnd(12)}begins at ${begins}, takes ${takes.median} (${takes.least} to ${takes.most})`);
    }
    console.log(wrong.length ? `FAILED\n${wrong.join("\n")}` : "ok");
  }
  process.exitCode = wrong.length ? 1 : 0;
}

await main();
