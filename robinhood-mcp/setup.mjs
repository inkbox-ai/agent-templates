// Interactive setup: sign in to the upstream service, pick the Inkbox agent, start the
// bridge on the agent's tunnel, and register it as the agent's hosted call MCP connection.
//
// Usage: npm run setup [-- --all-tools] [--rotate-key] [--fresh-login]
import crypto from "node:crypto";
import path from "node:path";
import net from "node:net";
import { spawn } from "node:child_process";
import { existsSync, readFileSync, rmSync, writeFileSync, chmodSync } from "node:fs";
import { createInterface } from "node:readline/promises";
import { Inkbox } from "@inkbox/sdk";
import { ROOT, TEMPLATE, CALLBACK_PORT, createUpstream, listAllTools } from "./lib/upstream.mjs";

const argv = new Set(process.argv.slice(2));
const ENV_PATH = path.join(ROOT, ".env");
const CONSOLE_URL = (process.env.INKBOX_CONSOLE_URL ?? "https://console.inkbox.ai").replace(/\/$/, "");
const bold = (s) => `\x1b[1m${s}\x1b[0m`;
const green = (s) => `\x1b[32m${s}\x1b[0m`;
const dim = (s) => `\x1b[2m${s}\x1b[0m`;
const step = (n, s) => console.log(`\n${bold(`[${n}/5]`)} ${s}`);
const ok = (s) => console.log(`  ${green("✓")} ${s}`);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const rl = createInterface({ input: process.stdin, output: process.stdout });
let muted = false;
rl._writeToOutput = (s) => rl.output.write(muted ? (s.includes("\n") ? "\n" : "") : s);

/** Prompt without echoing what is typed (API keys stay off screen and out of recordings). */
async function askSecret(q) {
  process.stdout.write(q);
  muted = true;
  try {
    return (await rl.question("")).trim();
  } finally {
    muted = false;
  }
}

function readEnv() {
  if (!existsSync(ENV_PATH)) return {};
  return Object.fromEntries(
    readFileSync(ENV_PATH, "utf8").split("\n").filter((l) => /^[A-Z_]+=/.test(l)).map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)]),
  );
}

const portFree = (port) =>
  new Promise((resolve) => {
    const s = net.createServer().once("error", () => resolve(false)).once("listening", () => s.close(() => resolve(true)));
    s.listen(port, "127.0.0.1");
  });

async function pickPort(preferred) {
  for (let p = preferred; p < preferred + 50; p++) if (await portFree(p)) return p;
  throw new Error(`no free port near ${preferred}`);
}

const runScript = (name, stdio) =>
  new Promise((resolve, reject) =>
    spawn("bash", [path.join(ROOT, name)], { stdio }).on("exit", (c) => (c === 0 ? resolve() : reject(new Error(`${name} failed`)))),
  );

async function fetchJson(url, ms = 10_000) {
  try {
    const r = await fetch(url, { signal: AbortSignal.timeout(ms) });
    return r.ok ? await r.json() : null;
  } catch {
    return null;
  }
}

async function main() {
  const previous = readEnv();
  console.log(bold(`\n${TEMPLATE.service} → Inkbox call agent setup\n`));

  // ---- 1. Sign-in link -------------------------------------------------------------
  step(1, `Sign in to ${TEMPLATE.service}`);
  if (argv.has("--fresh-login")) rmSync(path.join(ROOT, ".mcp-auth"), { recursive: true, force: true });
  const { client, transport } = createUpstream({ name: `${TEMPLATE.service} setup`, stderr: "pipe" });
  let stderr = "";
  const authUrl = new Promise((resolve) => {
    transport.stderr.on("data", (chunk) => {
      stderr += chunk.toString();
      const m = /authorize this client by visiting:\s*(https:\/\/\S+)/.exec(stderr);
      if (m) resolve(m[1]);
    });
  });
  const connected = client.connect(transport, { timeout: 630_000 }).then(() => "connected");
  const first = await Promise.race([authUrl, connected]).catch((err) => {
    throw new Error(`could not reach ${TEMPLATE.upstreamUrl}: ${err.message}\n${stderr.slice(-800)}`);
  });

  // ---- 2. Callback URL ---------------------------------------------------------------
  step(2, "Finish sign-in");
  if (first === "connected") {
    ok(`already signed in to ${TEMPLATE.service} (saved session in .mcp-auth/)`);
  } else {
    const link = new URL(first);
    console.log(`\n  Open this link, approve access, then copy the URL your browser lands on:\n\n  ${bold(first)}\n`);
    console.log(dim(`  The browser ends on a localhost:${CALLBACK_PORT} page that may not load. That is expected; copy its URL.\n`));
    for (;;) {
      const pasted = (await rl.question("  Paste the callback URL: ")).trim();
      let cb;
      try {
        cb = new URL(pasted);
      } catch {
        console.log("  That is not a URL. Copy the full address bar contents.");
        continue;
      }
      if (cb.searchParams.get("error")) throw new Error(`sign-in was declined: ${cb.searchParams.get("error_description") ?? cb.searchParams.get("error")}`);
      if (!cb.searchParams.get("code")) {
        console.log("  No ?code= in that URL. Approve access first, then copy the localhost URL.");
        continue;
      }
      if (cb.searchParams.get("state") !== link.searchParams.get("state")) {
        console.log("  That URL belongs to a different sign-in attempt. Use the link above.");
        continue;
      }
      // Deliver the redirect locally, so no port forwarding to this machine is needed.
      await fetch(`http://127.0.0.1:${CALLBACK_PORT}${cb.pathname}${cb.search}`).catch(() => {});
      break;
    }
    await connected;
    ok(`signed in to ${TEMPLATE.service}`);
  }
  const tools = await listAllTools(client);
  const readOnly = tools.filter((t) => t.annotations?.readOnlyHint === true).length;
  ok(`${tools.length} tools available (${readOnly} read-only)`);
  await client.close(); // tokens are saved; the bridge starts its own session

  // ---- 3. Inkbox agent ---------------------------------------------------------------
  step(3, "Connect your Inkbox agent");
  let inkbox, handle;
  let envKey = process.env.INKBOX_API_KEY; // non-interactive runs; otherwise prompt
  if (!envKey) {
    console.log(`\n  No agent yet? Create one in the Inkbox console:\n\n  ${bold(`${CONSOLE_URL}/manage-agents?create=true`)}\n`);
    console.log(dim(`  Then copy its API key from the setup screen, or create a key scoped to the agent at ${CONSOLE_URL}/api-keys\n`));
  }
  for (;;) {
    const apiKey = envKey ?? (await askSecret("  Inkbox agent API key (hidden): "));
    envKey = undefined;
    try {
      inkbox = new Inkbox({ apiKey, ...(process.env.INKBOX_BASE_URL && { baseUrl: process.env.INKBOX_BASE_URL }) });
      await inkbox.whoami();
      const identities = await inkbox.identities.list();
      if (!identities.length) throw new Error("this key cannot see any agent identities");
      if (identities.length === 1) handle = identities[0].agentHandle;
      else {
        identities.forEach((x, i) => console.log(`    ${i + 1}. ${x.agentHandle}`));
        const n = Number(await rl.question("  Which agent? "));
        handle = identities[n - 1]?.agentHandle;
        if (!handle) throw new Error("no agent selected");
      }
      previous.INKBOX_API_KEY = apiKey;
      break;
    } catch (err) {
      console.log(`  That key did not work (${err.message}). Try again.`);
    }
  }
  ok(`agent: ${bold(handle)}`);
  const tunnels = await inkbox.tunnels.list();
  if (!tunnels.some((t) => t.tunnelName === handle)) {
    await inkbox.identities.createTunnel(handle);
    ok("created the agent's tunnel");
  }
  const publicBase = `https://${handle}.inkboxwire.com`;
  ok(`tunnel: ${publicBase}`);

  // ---- 4. Start the bridge -----------------------------------------------------------
  step(4, "Start the MCP bridge");
  await runScript("stop.sh", "ignore"); // a previous bridge releases its port and tunnel
  const bridgeKey = !argv.has("--rotate-key") && previous.BRIDGE_API_KEY?.length >= 32 ? previous.BRIDGE_API_KEY : crypto.randomBytes(32).toString("hex");
  const port = await pickPort(Number(previous.PORT ?? 8787));
  const toolMode = argv.has("--all-tools") ? "all" : (previous.TOOL_MODE ?? "read-only");
  const envOut = {
    ...previous,
    BRIDGE_API_KEY: bridgeKey,
    AGENT_HANDLE: handle,
    PORT: String(port),
    AUTH_CALLBACK_PORT: CALLBACK_PORT,
    TOOL_MODE: toolMode,
  };
  writeFileSync(ENV_PATH, Object.entries(envOut).map(([k, v]) => `${k}=${v}`).join("\n") + "\n", { mode: 0o600 });
  chmodSync(ENV_PATH, 0o600);
  ok(".env written (mode 600)");

  try {
    const icon = await fetch(TEMPLATE.faviconUrl, { signal: AbortSignal.timeout(10_000) });
    if (icon.ok) writeFileSync(path.join(ROOT, "favicon.ico"), Buffer.from(await icon.arrayBuffer()));
    ok(`${TEMPLATE.service} icon saved`);
  } catch {
    console.log(dim("  (could not download the service icon; the console will show a generic one)"));
  }

  await runScript("restart.sh", "inherit");
  let health = null;
  for (let i = 0; i < 60 && health?.upstream !== "up"; i++) {
    await sleep(2000);
    health = await fetchJson(`${publicBase}/healthz`);
  }
  if (health?.upstream !== "up") throw new Error(`bridge did not come up on ${publicBase}; see ${path.join(ROOT, "bridge.log")}`);
  ok(`bridge live at ${publicBase}/mcp (tools: ${toolMode})`);

  // ---- 5. Hosted call MCP connection -------------------------------------------------
  step(5, "Add it to the agent's call tools");
  const url = `${publicBase}/mcp`;
  const agentId = (await inkbox.identities.get(handle)).id;
  const auth = { type: "bearer", token: bridgeKey };
  const existing = (await inkbox.hostedAgent.listMcpServers({ agentIdentityId: agentId })).find((c) => c.url === url);
  const conn = existing
    ? await inkbox.hostedAgent.updateMcpServer(existing.id, { auth, enabled: true, expectedVersion: existing.configVersion })
    : await inkbox.hostedAgent.createMcpServer(
        { label: TEMPLATE.connectionLabel, url, transport: "streamable_http", auth, enabled: true, agentIdentityId: agentId },
        { idempotencyKey: crypto.randomUUID() },
      );
  ok(`${existing ? "updated" : "created"} connection "${conn.label}"`);

  const test = await inkbox.hostedAgent.testMcpServer(conn.id);
  if (!test.success) throw new Error(`Inkbox could not reach the bridge (${test.code})`);
  ok("Inkbox connection test passed");

  await inkbox.hostedAgent.refreshMcpServer(conn.id, { idempotencyKey: crypto.randomUUID() });
  let count = 0;
  for (let i = 0; i < 24 && !count; i++) {
    await sleep(5000);
    let cursor;
    count = 0;
    do {
      const page = await inkbox.hostedAgent.getMcpCatalog(conn.id, cursor ? { cursor } : {});
      count += page.tools.length;
      cursor = page.nextCursor;
    } while (cursor);
  }
  ok(count ? `${count} tools ready for calls` : "tool list still syncing; it will appear in the console shortly");

  console.log(`\n${green(bold("Done."))} Call ${bold(handle)} and ask about your ${TEMPLATE.service} account.`);
  console.log(`  Your agent in the console: ${bold(`${CONSOLE_URL}/identities/agent?identity=${encodeURIComponent(handle)}`)}`);
  console.log(dim(`  Endpoint: ${url}`));
  console.log(dim(`  Tools: ${toolMode}${toolMode === "read-only" ? " (re-run with --all-tools to allow trading)" : ""}`));
  console.log(dim(`  Logs: ${path.join(ROOT, "bridge.log")} · restart: ./restart.sh · stop: ./stop.sh\n`));
}

main()
  .then(() => process.exit(0))
  .catch((err) => {
    console.error(`\n  ✗ ${err.message}\n`);
    process.exit(1);
  })
  .finally(() => rl.close());
