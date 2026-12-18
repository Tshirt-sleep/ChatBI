import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  // The app's env file lives at the repository root while Vite runs in frontend/.
  const rootEnv = loadEnv(mode, '..', '')
  const amapSecurityCode = process.env.AMAP_SECURITY_JS_CODE || rootEnv.AMAP_SECURITY_JS_CODE
  return {
    envDir: '..',
    plugins: [react(), tailwindcss()],
    server: {
      port: 5173,
      proxy: {
        '/api': process.env.VITE_API_PROXY_TARGET || 'http://localhost:8000',
        '/_AMapService': {
          target: 'https://webapi.amap.com',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/_AMapService/, ''),
          configure(proxy) {
            proxy.on('proxyReq', (proxyReq) => {
              const [pathname, query = ''] = proxyReq.path.split('?', 2)
              const params = new URLSearchParams(query)
              if (amapSecurityCode) params.set('jscode', amapSecurityCode)
              proxyReq.path = `${pathname}?${params.toString()}`
            })
          },
        },
      },
    },
  }
})
