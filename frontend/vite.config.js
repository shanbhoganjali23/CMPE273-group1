import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// In development the dashboard talks to the control service through the same /api prefix the production gateway uses.
const control = process.env.VITE_CONTROL_URL || 'http://localhost:8002';
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { '/api': { target: control, changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, '') } } },
  preview: { port: 4173, proxy: { '/api': { target: control, changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, '') } } },
  test: { environment: 'jsdom', globals: true },
});
