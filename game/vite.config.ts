import { defineConfig } from 'vite';

export default defineConfig({
  // Relative base so the built bundle also works from file:// inside Electron.
  base: './',
  server: {
    port: 5173,
    strictPort: true,
  },
  build: {
    target: 'es2022',
    chunkSizeWarningLimit: 4096,
  },
});
