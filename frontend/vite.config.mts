import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
  const root = fileURLToPath(new URL('..', import.meta.url));
  const env = loadEnv(mode, root, 'SOC_API_');
  const host = env.SOC_API_HOST || '127.0.0.1';
  const proxyHost = host === '0.0.0.0' ? '127.0.0.1' : host;
  const proxyAddress = proxyHost.includes(':') ? `[${proxyHost}]` : proxyHost;
  const port = env.SOC_API_PORT || '8000';

  return {
    plugins: [react()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: { '/api': `http://${proxyAddress}:${port}` },
    },
  };
});
