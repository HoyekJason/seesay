import fs from 'node:fs'
import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { searchForWorkspaceRoot } from 'vite'
import { defineConfig } from 'vitest/config'

// HTTPS with the mkcert certificate (same one as the backend and the phone app).
const certDir = path.resolve(import.meta.dirname, '../infrastructure/certs')
const certFile = path.join(certDir, 'server.pem')
const keyFile = path.join(certDir, 'server-key.pem')
const https =
  fs.existsSync(certFile) && fs.existsSync(keyFile)
    ? { cert: fs.readFileSync(certFile), key: fs.readFileSync(keyFile) }
    : undefined
if (!https) console.warn('[dashboard] no certificate in infrastructure/certs — serving HTTP')

// /api and /ws are forwarded to the backend so the browser only talks to one origin.
const backend = process.env.BACKEND_URL ?? 'https://localhost:8000'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(import.meta.dirname, 'src') } },
  server: {
    host: true,
    port: 5174,
    strictPort: true,
    https,
    // The evaluation page bundles ../eval/results/*.json (outside this folder).
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), path.resolve(import.meta.dirname, '../eval/results')] },
    proxy: {
      '/api': { target: backend, changeOrigin: true, secure: false },
      '/ws': { target: backend, changeOrigin: true, secure: false, ws: true },
    },
  },
  test: {
    environment: 'node',
  },
})
