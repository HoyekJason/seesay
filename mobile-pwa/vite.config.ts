import fs from 'node:fs'
import path from 'node:path'
import react from '@vitejs/plugin-react'
import { VitePWA } from 'vite-plugin-pwa'
import { defineConfig } from 'vitest/config'

// HTTPS with the mkcert certificate (camera, mic and WebRTC need a trusted HTTPS origin on iOS).
// Without the certificate the dev server falls back to HTTP: fine on the PC, not on the iPhone.
const certDir = path.resolve(import.meta.dirname,'../infrastructure/certs')
const certFile = path.join(certDir, 'server.pem')
const keyFile = path.join(certDir, 'server-key.pem')
const https =
  fs.existsSync(certFile) && fs.existsSync(keyFile)
    ? { cert: fs.readFileSync(certFile), key: fs.readFileSync(keyFile) }
    : undefined
if (!https) console.warn('[mobile-pwa] no certificate in infrastructure/certs — serving HTTP')

// The phone only talks to this origin; /api and /ws are forwarded to the backend.
const backend = process.env.BACKEND_URL ?? 'https://localhost:8000'

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['icon.svg'],
      manifest: {
        name: 'Describe the World',
        short_name: 'Describe',
        description: 'Voice assistant that describes what the camera sees.',
        lang: 'en',
        display: 'standalone',
        orientation: 'portrait',
        background_color: '#000000',
        theme_color: '#000000',
        icons: [{ src: 'icon.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any' }],
      },
    }),
  ],
  server: {
    host: true,
    port: 5173,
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
