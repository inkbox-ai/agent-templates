// Spawns mcp-remote (stdio) for the template's upstream MCP server.
// OAuth tokens live in this template's .mcp-auth/ so each checkout signs in on its own.
import path from "node:path";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const TEMPLATE = JSON.parse(readFileSync(path.join(ROOT, "template.json"), "utf8"));
export const UPSTREAM_URL = process.env.UPSTREAM_URL ?? TEMPLATE.upstreamUrl;
export const CALLBACK_PORT = String(process.env.AUTH_CALLBACK_PORT ?? TEMPLATE.callbackPort);

/**
 * Build an MCP client wired to a fresh mcp-remote child.
 *
 * Args:
 *   name: client name reported to the upstream server.
 *   stderr: "pipe" to capture the sign-in URL, "inherit" to log it, "ignore" to drop it.
 *
 * Returns:
 *   { client, transport } — call client.connect(transport, { timeout }) to start it.
 */
export function createUpstream({ name, stderr = "inherit" }) {
  const client = new Client({ name, version: "1.0.0" });
  const transport = new StdioClientTransport({
    command: process.execPath,
    args: [path.join(ROOT, "node_modules", "mcp-remote", "dist", "proxy.js"), UPSTREAM_URL, CALLBACK_PORT, "--auth-timeout", "600"],
    env: { ...process.env, MCP_REMOTE_CONFIG_DIR: process.env.MCP_REMOTE_CONFIG_DIR ?? path.join(ROOT, ".mcp-auth") },
    stderr,
  });
  return { client, transport };
}

/** List every upstream tool across pages. */
export async function listAllTools(client) {
  const tools = [];
  let cursor;
  do {
    const page = await client.listTools(cursor ? { cursor } : {});
    tools.push(...page.tools);
    cursor = page.nextCursor;
  } while (cursor);
  return tools;
}
