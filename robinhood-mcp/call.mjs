// Call one upstream tool directly with the saved sign-in, bypassing the bridge's tool filter.
// For operator use only (e.g. a one-off order). Usage: npm run call -- <tool> '<json args>'
import { createUpstream } from "./lib/upstream.mjs";

const [tool, args = "{}"] = process.argv.slice(2);
if (!tool) {
  console.error("usage: npm run call -- <tool> '<json args>'");
  process.exit(1);
}
const { client, transport } = createUpstream({ name: "operator call", stderr: "ignore" });
await client.connect(transport, { timeout: 60_000 });
const res = await client.callTool({ name: tool, arguments: JSON.parse(args) }, undefined, { timeout: 60_000 });
console.log(JSON.stringify(res.structuredContent ?? res.content, null, 2));
await client.close();
