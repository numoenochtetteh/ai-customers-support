import type { Entry } from "../lib/types.ts"
import { createFixtures } from "./data.ts"

export function parseKnowledgeBase(files: Record<string, string>): Entry[] {
  return Object.entries(files).sort(([a], [b]) => a.localeCompare(b)).flatMap(([path, markdown]) => {
    const section = path.split("/").at(-1)!.replace(/\.md$/, "")
    return markdown.replace(/\r\n/g, "\n").split("\n## ").slice(1).map((block) => {
      const split = block.indexOf("\n")
      return { id: 0, section, title: block.slice(0, split).trim(), content: block.slice(split + 1).trim() }
    })
  }).map((entry, index) => ({ ...entry, id: index + 1 }))
}

export function createDemoStore(initialEntries: Entry[]) {
  const fixtures = createFixtures()
  const entries = structuredClone(initialEntries)
  // No fetch, storage, credentials or backend fallback is used in this module.
  return function request<T>(path: string, init: RequestInit = {}): T {
    const method = (init.method ?? "GET").toUpperCase()
    let result: unknown
    if (method === "GET" && path === "/login") result = { ok: true }
    else if (method === "GET" && path === "/tickets") result = fixtures.tickets
    else if (method === "GET" && path === "/events") result = fixtures.events
    else if (method === "GET" && path === "/knowledge-base") result = entries
    else if (method === "POST" && path === "/poll") result = { messages: 0 }
    else if (method === "GET" && /^\/tickets\/\d+\/messages$/.test(path)) {
      result = fixtures.messages[Number(path.split("/")[2])]
      if (!result) throw new Error("Unknown demo ticket")
    } else if (method === "PUT" && /^\/knowledge-base\/\d+$/.test(path)) {
      const entry = entries.find((item) => item.id === Number(path.split("/")[2]))
      if (!entry || typeof init.body !== "string") throw new Error("Invalid demo edit")
      const update: unknown = JSON.parse(init.body)
      if (!update || typeof update !== "object" || !("title" in update) || !("content" in update) ||
          typeof update.title !== "string" || typeof update.content !== "string") {
        throw new Error("Invalid demo entry")
      }
      entry.title = update.title
      entry.content = update.content
      result = entry
    } else {
      throw new Error(`Unsupported demo operation: ${method} ${path}`)
    }
    return structuredClone(result) as T
  }
}
