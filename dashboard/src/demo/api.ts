import { createDemoStore, parseKnowledgeBase } from "./store.ts"

const files = import.meta.glob<string>("../../../knowledge_base/*.md", {
  query: "?raw", import: "default", eager: true,
})
const request = createDemoStore(parseKnowledgeBase(files))
let loggedIn = true // Open directly for screenshots. Reload restores the demo.

export function saveLogin(username: string, password: string) {
  loggedIn = username === "demo" && password === "demo"
}

export function logout() {
  loggedIn = false
}

export function isLoggedIn() {
  return loggedIn
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (!loggedIn) throw new Error("Use demo / demo for the local demo")
  return request<T>(path, init)
}
