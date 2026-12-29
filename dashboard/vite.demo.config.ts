import { resolve } from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

// A separate development entry point: never enabled by a production env flag.
export default defineConfig(({ command, isPreview }) => {
  if (command !== "serve" || isPreview) {
    throw new Error("Demo is localhost development only. Use npm run demo.")
  }
  return {
    envFile: false,
    plugins: [
      react(),
      tailwindcss(),
      {
        name: "isolated-portfolio-demo",
        configResolved(config) {
          if (config.server.host !== "127.0.0.1" || config.server.port !== 5177 ||
              Object.keys(config.server.proxy ?? {}).length !== 0) {
            throw new Error("Demo must use 127.0.0.1:5177 with no API proxy.")
          }
        },
        configureServer(server) {
          server.middlewares.use((req, res, next) => {
            // Fail closed if future UI code accidentally makes an HTTP API call.
            if (req.url?.split("?")[0]?.startsWith("/api")) {
              res.statusCode = 410
              res.setHeader("Content-Type", "application/json")
              res.end(JSON.stringify({ error: "Demo has no backend connection" }))
              return
            }
            next()
          })
        },
        transformIndexHtml(html) {
          return html.replace("<title>vite-app</title>", "<title>Harbor &amp; Pine | Local demo</title>")
        },
      },
    ],
    resolve: {
      alias: [
        { find: /^@\/lib\/api$/, replacement: resolve(import.meta.dirname, "src/demo/api.ts") },
        { find: "@", replacement: resolve(import.meta.dirname, "src") },
      ],
    },
    server: {
      host: "127.0.0.1",
      port: 5177,
      strictPort: true,
      proxy: {},
      fs: {
        strict: true,
        allow: [resolve(import.meta.dirname), resolve(import.meta.dirname, "../knowledge_base")],
      },
      headers: {
        "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self' ws://127.0.0.1:5177; form-action 'none'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
      },
    },
  }
})
