// MCP bridge: mcp-remote (stdio, holds the upstream OAuth session)
// -> streamable-HTTP MCP on 127.0.0.1 behind a bearer API key
// -> published at https://<AGENT_HANDLE>.inkboxwire.com/mcp through the agent's Inkbox tunnel.
import http from "node:http";
import crypto from "node:crypto";
import path from "node:path";
import { readFile } from "node:fs/promises";
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import {
  CallToolRequestSchema,
  CallToolResultSchema,
  GetPromptRequestSchema,
  ListPromptsRequestSchema,
  ListResourcesRequestSchema,
  ListResourceTemplatesRequestSchema,
  ListToolsRequestSchema,
  ReadResourceRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";
import { ROOT, TEMPLATE, UPSTREAM_URL, createUpstream, listAllTools } from "./lib/upstream.mjs";

const env = process.env;
const PORT = Number(env.PORT ?? 8787);
const BRIDGE_API_KEY = env.BRIDGE_API_KEY;
const AGENT_HANDLE = env.AGENT_HANDLE; // unset = local only, no tunnel
const TOOL_MODE = env.TOOL_MODE ?? "read-only"; // read-only | all
const TOOL_TIMEOUT_MS = Number(env.TOOL_TIMEOUT_MS ?? 60_000);
const list = (v) => (v ? new Set(v.split(",").map((s) => s.trim()).filter(Boolean)) : null);
const ALLOW_TOOLS = list(env.ALLOW_TOOLS);
const DENY_TOOLS = list(env.DENY_TOOLS);

if (!BRIDGE_API_KEY || BRIDGE_API_KEY.length < 32) {
  console.error("BRIDGE_API_KEY must be set (>= 32 chars). Run `npm run setup`, or: openssl rand -hex 32");
  process.exit(1);
}
if (!["read-only", "all"].includes(TOOL_MODE)) {
  console.error(`TOOL_MODE must be "read-only" or "all", got "${TOOL_MODE}"`);
  process.exit(1);
}

const log = (...a) => console.error(new Date().toISOString(), ...a);

// ---------- upstream: one long-lived mcp-remote child, reconnected on exit ----------
let upstream = null; // Promise<Client>
let upstreamState = "idle"; // idle | connecting | up
const readOnlyTools = new Map(); // tool name -> readOnlyHint, refreshed on every listing

function connectUpstream() {
  const { client, transport } = createUpstream({ name: `${TEMPLATE.service} bridge` });
  upstreamState = "connecting";
  // Long timeout: without saved tokens, initialize waits for a browser sign-in (see `npm run setup`).
  const ready = client.connect(transport, { timeout: 630_000 }).then(() => {
    upstreamState = "up";
    log("upstream connected:", client.getServerVersion()?.name ?? UPSTREAM_URL);
    return client;
  });
  client.onclose = () => {
    log("upstream closed; reconnecting on next request");
    if (upstream === ready) (upstream = null), (upstreamState = "idle");
  };
  ready.catch((err) => {
    log("upstream connect failed:", err.message);
    if (upstream === ready) (upstream = null), (upstreamState = "idle");
  });
  return ready;
}

const getUpstream = () => (upstream ??= connectUpstream());

const remember = (tools) => tools.forEach((t) => readOnlyTools.set(t.name, t.annotations?.readOnlyHint === true));

function toolAllowed(name) {
  if (TOOL_MODE === "read-only" && readOnlyTools.get(name) !== true) return false;
  return (!ALLOW_TOOLS || ALLOW_TOOLS.has(name)) && !DENY_TOOLS?.has(name);
}

// ---------- downstream: stateless MCP server per HTTP request, forwarding upstream ----------
async function buildServer() {
  const up = await getUpstream();
  const caps = up.getServerCapabilities() ?? {};
  const server = new Server(
    { name: `${TEMPLATE.service.toLowerCase()}-mcp-bridge`, version: "1.0.0" },
    {
      capabilities: {
        ...(caps.tools && { tools: {} }),
        ...(caps.prompts && { prompts: {} }),
        ...(caps.resources && { resources: {} }),
      },
      instructions: up.getInstructions(),
    },
  );

  if (caps.tools) {
    server.setRequestHandler(ListToolsRequestSchema, async (req) => {
      const res = await up.listTools(req.params);
      remember(res.tools);
      return { ...res, tools: res.tools.filter((t) => toolAllowed(t.name)) };
    });
    server.setRequestHandler(CallToolRequestSchema, async (req) => {
      const { name } = req.params;
      // A call can arrive before any listing in this process; learn annotations first.
      if (TOOL_MODE === "read-only" && !readOnlyTools.has(name)) remember(await listAllTools(up));
      if (!toolAllowed(name)) {
        log("blocked tool call:", name);
        return { isError: true, content: [{ type: "text", text: `Tool "${name}" is not enabled on this bridge.` }] };
      }
      log("tool call:", name); // never log arguments; they can hold account/order details
      return up.callTool(req.params, CallToolResultSchema, { timeout: TOOL_TIMEOUT_MS });
    });
  }
  if (caps.prompts) {
    server.setRequestHandler(ListPromptsRequestSchema, (req) => up.listPrompts(req.params));
    server.setRequestHandler(GetPromptRequestSchema, (req) => up.getPrompt(req.params));
  }
  if (caps.resources) {
    server.setRequestHandler(ListResourcesRequestSchema, (req) => up.listResources(req.params));
    server.setRequestHandler(ListResourceTemplatesRequestSchema, (req) => up.listResourceTemplates(req.params));
    server.setRequestHandler(ReadResourceRequestSchema, (req) => up.readResource(req.params));
  }
  return server;
}

// ---------- HTTP front door with bearer auth ----------
const favicon = await readFile(path.join(ROOT, "favicon.ico")).catch(() => null);
const expected = crypto.createHash("sha256").update(BRIDGE_API_KEY).digest();

function authorized(req) {
  const m = /^Bearer\s+(.+)$/i.exec(req.headers.authorization ?? "");
  if (!m) return false;
  const got = crypto.createHash("sha256").update(m[1].trim()).digest();
  return crypto.timingSafeEqual(got, expected);
}

function readJson(req, limit = 1_000_000) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on("data", (c) => {
      size += c.length;
      if (size > limit) {
        reject(Object.assign(new Error("body too large"), { status: 413 }));
        req.destroy();
      } else chunks.push(c);
    });
    req.on("end", () => {
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString("utf8")));
      } catch {
        reject(Object.assign(new Error("invalid JSON"), { status: 400 }));
      }
    });
    req.on("error", reject);
  });
}

const send = (res, status, body, headers = {}) => {
  res.writeHead(status, { "content-type": "application/json", ...headers });
  res.end(JSON.stringify(body));
};

const httpServer = http.createServer(async (req, res) => {
  const { pathname } = new URL(req.url, "http://x");
  if (pathname === "/healthz") return send(res, 200, { ok: true, upstream: upstreamState });
  // Public so dashboards that probe <origin>/favicon.ico show the upstream service's icon.
  if (pathname === "/favicon.ico" && favicon) {
    res.writeHead(200, { "content-type": "image/x-icon", "cache-control": "public, max-age=86400" });
    return res.end(favicon);
  }
  if (pathname !== "/mcp") return send(res, 404, { error: "not found" });
  if (!authorized(req)) return send(res, 401, { error: "unauthorized" }, { "www-authenticate": "Bearer" });
  // Stateless mode: no server-initiated SSE stream or session teardown to serve.
  if (req.method !== "POST") return send(res, 405, { error: "method not allowed" }, { allow: "POST" });

  try {
    const body = await readJson(req);
    const server = await buildServer();
    const transport = new StreamableHTTPServerTransport({ sessionIdGenerator: undefined, enableJsonResponse: true });
    res.on("close", () => {
      transport.close();
      server.close();
    });
    await server.connect(transport);
    await transport.handleRequest(req, res, body);
  } catch (err) {
    log("request failed:", err.message);
    if (!res.headersSent) {
      send(res, err.status ?? 502, { jsonrpc: "2.0", id: null, error: { code: -32603, message: err.status ? err.message : "upstream unavailable" } });
    }
  }
});

httpServer.listen(PORT, "127.0.0.1", async () => {
  log(`bridge listening on http://127.0.0.1:${PORT}/mcp -> ${UPSTREAM_URL} (tools: ${TOOL_MODE})`);
  if (ALLOW_TOOLS) log("tool allowlist:", [...ALLOW_TOOLS].join(", "));
  if (DENY_TOOLS) log("tool denylist:", [...DENY_TOOLS].join(", "));
  getUpstream().catch(() => {});

  if (!AGENT_HANDLE) return log("AGENT_HANDLE unset: local only, no tunnel");
  const { Inkbox } = await import("@inkbox/sdk");
  const { connect } = await import("@inkbox/sdk/tunnels/connect");
  const inkbox = new Inkbox({ apiKey: env.INKBOX_API_KEY, ...(env.INKBOX_BASE_URL && { baseUrl: env.INKBOX_BASE_URL }) });
  const listener = await connect(inkbox, {
    name: AGENT_HANDLE,
    forwardTo: `http://127.0.0.1:${PORT}`,
    onStatus: (s) => log("tunnel:", s),
  });
  log(`public MCP URL: ${listener.publicUrl}/mcp`);
  listener.wait().then(
    () => process.exit(0),
    (err) => {
      log("tunnel stopped:", err.message);
      process.exit(1);
    },
  );
});
