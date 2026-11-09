import fs from 'node:fs'
import path from 'node:path'
import react from '@vitejs/plugin-react'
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
  plugins: [react()],
  server: {
    host: true,
    port: 5174,
    strictPort: true,
    https,
    proxy: {
      '/api': { target: backend, changeOrigin: true, secure: false },
      '/ws': { target: backend, changeOrigin: true, secure: false, ws: true },
    },
  },
  test: {
    environment: 'node',
  },
})
