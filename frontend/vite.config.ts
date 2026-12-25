import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv, type Plugin } from 'vite';

const explorerPath = /^\/api\/explorer(?:\/(?:context|overview))?(?:\?|$)/;

function localExplorer(): Plugin {
  const configure: Plugin['configureServer'] = server => {
    server.middlewares.use((request, response, next) => {
      if (!explorerPath.test(request.url ?? '')) return next();
      const address = server.httpServer?.address();
      const headers = request.headersDistinct;
      const host = typeof address === 'object' && address ? `127.0.0.1:${address.port}` : '';
      const origin = headers.origin;
      const site = headers['sec-fetch-site'];
      if (request.socket.remoteAddress !== '127.0.0.1' || !host ||
          headers.host?.length !== 1 || headers.host[0] !== host ||
          (origin && (origin.length !== 1 || origin[0] !== `http://${host}`)) ||
          (site && (site.length !== 1 || !['none', 'same-origin'].includes(site[0] ?? '')))) {
        response.writeHead(403, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
        response.end(JSON.stringify({ detail: 'Local Explorer request required' }));
        return;
      }
      next();
    });
  };
  return { name: 'local-explorer-proxy', configureServer: configure };
}

export default defineConfig(({ mode }) => {
  const root = fileURLToPath(new URL('..', import.meta.url));
  const env = loadEnv(mode, root, 'SOC_API_');
  const host = env.SOC_API_HOST || '127.0.0.1';
  const proxyHost = host === '0.0.0.0' ? '127.0.0.1' : host;
  const proxyAddress = proxyHost.includes(':') ? `[${proxyHost}]` : proxyHost;
  const port = env.SOC_API_PORT || '8000';
  const explorerPort = loadEnv(mode, root, 'SOC_EXPLORER_').SOC_EXPLORER_PORT || '8010';
  if (!/^\d{1,5}$/.test(explorerPort) || Number(explorerPort) < 1024 || Number(explorerPort) > 65535) {
    throw new Error('Invalid Explorer loopback port');
  }
  const explorerOrigin = `http://127.0.0.1:${Number(explorerPort)}`;
  const mainOrigin = `http://${proxyAddress}:${port}`;
  const mainProxy = {
    // GraphRAG validates Origin against the original loopback Host.
    '^/api/v1/graphrag(?:/|$)': { target: mainOrigin, changeOrigin: false },
    '^/api/v1/(?:environments|sources)(?:/|$)': { target: mainOrigin, changeOrigin: false },
    '/api': mainOrigin,
  };

  return {
    plugins: [react(), localExplorer()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        [explorerPath.source]: {
          target: explorerOrigin,
          changeOrigin: true,
          configure(proxy) {
            proxy.on('proxyReq', (outgoing, incoming) => {
              if (incoming.headers.origin) outgoing.setHeader('Origin', explorerOrigin);
            });
          },
        },
        ...mainProxy,
      },
    },
    // The guarded Explorer proxy is enabled only on the loopback development server.
    preview: { proxy: mainProxy },
  };
});
