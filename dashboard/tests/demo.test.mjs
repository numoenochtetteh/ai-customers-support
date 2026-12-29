import assert from "node:assert/strict"
import { readFile, readdir } from "node:fs/promises"
import { fileURLToPath } from "node:url"
import { resolve } from "node:path"
import { after, before, test } from "node:test"
import { createDemoStore, parseKnowledgeBase } from "../src/demo/store.ts"
import { createFixtures } from "../src/demo/data.ts"

const root = fileURLToPath(new URL("../", import.meta.url))
const kbRoot = resolve(root, "../knowledge_base")
const files = Object.fromEntries(await Promise.all(
  (await readdir(kbRoot)).filter((name) => name.endsWith(".md")).map(async (name) =>
    [name, await readFile(resolve(kbRoot, name), "utf8")]),
))
const entries = parseKnowledgeBase(files)

test("demo knowledge base uses all 20 real entries across six sections", () => {
  assert.equal(entries.length, 20)
  assert.equal(new Set(entries.map((entry) => entry.section)).size, 6)
  assert.ok(entries.find((entry) => entry.title === "Sizes").content.includes("110 kg"))
})

test("all customer and support addresses are fictional example.com mailboxes", () => {
  const { tickets, messages } = createFixtures()
  assert.equal(tickets.length, 8)
  assert.deepEqual(new Set(tickets.map((ticket) => ticket.category)),
    new Set(["paddle-boards", "shelving", "returns-and-warranty", "shipping"]))
  assert.ok(tickets.some((ticket) => ticket.status === "escalated"))
  for (const ticket of tickets) {
    assert.match(ticket.customer_email, /^[a-z.]+@example\.com$/)
    assert.ok(messages[ticket.id].length >= 2)
    for (const message of messages[ticket.id]) {
      assert.match(message.from_address, /^[a-z.]+@example\.com$/)
      if (message.direction === "out") {
        assert.ok(message.body.endsWith("Harbor & Pine support"))
        assert.ok(message.body.split(/\s+/).length <= 150)
      }
    }
  }
})

test("every dashboard operation is in memory and polling sends nothing", (t) => {
  t.mock.method(globalThis, "fetch", () => { throw new Error("Network forbidden") })
  const api = createDemoStore(entries)
  assert.deepEqual(api("/login"), { ok: true })
  const before = api("/events")
  assert.deepEqual(api("/poll", { method: "POST" }), { messages: 0 })
  assert.deepEqual(api("/events"), before)
  assert.equal(api("/tickets/102/messages").length, 4)
  assert.equal(api("/tickets").length, 8)
  assert.equal(api("/knowledge-base").length, 20)
  assert.equal(globalThis.fetch.mock.callCount(), 0)
})

test("knowledge base edits cannot mutate seed data or another demo instance", () => {
  const api = createDemoStore(entries)
  const update = { title: "Screenshot draft", content: "Temporary demo content" }
  assert.equal(api("/knowledge-base/1", { method: "PUT", body: JSON.stringify(update) }).title, update.title)
  assert.equal(api("/knowledge-base")[0].title, update.title)
  assert.notEqual(entries[0].title, update.title)
  assert.notEqual(createDemoStore(entries)("/knowledge-base")[0].title, update.title)
  const tickets = api("/tickets")
  tickets[0].subject = "mutated"
  assert.notEqual(api("/tickets")[0].subject, "mutated")
})

test("unsupported routes and malformed mutations fail without backend fallback", (t) => {
  t.mock.method(globalThis, "fetch", () => { throw new Error("Network forbidden") })
  const api = createDemoStore(entries)
  for (const path of ["/unknown", "/tickets/999/messages", "https://example.com/api/poll"]) {
    assert.throws(() => api(path))
  }
  assert.throws(() => api("/tickets", { method: "DELETE" }))
  assert.throws(() => api("/knowledge-base/1", { method: "PUT", body: '{"title":42}' }))
  assert.throws(() => api("/knowledge-base/999", { method: "PUT", body: '{}' }))
  assert.equal(globalThis.fetch.mock.callCount(), 0)
})

let server
before(async () => {
  const { createServer } = await import("vite")
  server = await createServer({ root, configFile: resolve(root, "vite.demo.config.ts"), logLevel: "silent" })
  await server.listen()
})
after(async () => { await server?.close() })

test("demo server is loopback-only, has no proxy and blocks HTTP API calls", async () => {
  assert.equal(server.config.server.host, "127.0.0.1")
  assert.deepEqual(server.config.server.proxy, {})
  assert.equal(server.config.envFile, false)
  for (const [path, method] of [["/api/events", "GET"], ["/api/poll", "POST"], ["/api/knowledge-base/1", "PUT"]]) {
    const response = await fetch(`http://127.0.0.1:5177${path}`, { method })
    assert.equal(response.status, 410)
  }
  const index = await fetch("http://127.0.0.1:5177/")
  assert.match(index.headers.get("content-security-policy"), /connect-src 'self' ws:\/\/127\.0\.0\.1:5177/)
  assert.match(await index.text(), /Local demo/)
})

test("actual UI imports resolve to demo API and local knowledge-base modules", async () => {
  for (const path of ["/src/App.tsx", "/src/pages/events.tsx", "/src/pages/tickets.tsx", "/src/pages/login.tsx", "/src/pages/knowledge-base.tsx"]) {
    const app = await server.transformRequest(path)
    assert.match(app.code, /\/src\/demo\/api.ts/)
    assert.doesNotMatch(app.code, /\/src\/lib\/api.ts/)
  }
  const api = await server.transformRequest("/src/demo/api.ts")
  assert.match(api.code, /paddle-boards\.md/)
  assert.match(api.code, /shipping\.md/)
  assert.doesNotMatch(api.code, /sessionStorage|fetch\(/)
})

test("demo configuration refuses build, preview and public binding", async () => {
  const { resolveConfig } = await import("vite")
  const config = { root, configFile: resolve(root, "vite.demo.config.ts"), logLevel: "silent" }
  await assert.rejects(resolveConfig(config, "build"), /localhost development only/)
  await assert.rejects(resolveConfig(config, "serve", "production", "production", true), /localhost development only/)
  await assert.rejects(resolveConfig({ ...config, server: { host: "0.0.0.0" } }, "serve"), /127.0.0.1:5177/)
})
