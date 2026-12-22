import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig(({mode}) => {
  const env = loadEnv(mode, process.cwd(), '');
  const target = env.API_PROXY_TARGET || 'http://127.0.0.1:8000';
  return { plugins:[react()], server:{ port:5173, strictPort:true, proxy: { '/api/v1': {target,changeOrigin:false,ws:true}, '/__fixture':{target:'ws://127.0.0.1:8765',ws:true,changeOrigin:false} } }, build:{sourcemap:false} };
});
