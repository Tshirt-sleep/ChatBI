import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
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
            if (process.env.AMAP_SECURITY_JS_CODE) params.set('jscode', process.env.AMAP_SECURITY_JS_CODE)
            proxyReq.path = `${pathname}?${params.toString()}`
          })
        },
      },
    },
  },
})
