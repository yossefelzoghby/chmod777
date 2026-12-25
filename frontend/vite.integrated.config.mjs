import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
const here=path.dirname(fileURLToPath(import.meta.url));
export default defineConfig({
  root:path.join(here,'integrated'),
  plugins:[react()],
  build:{outDir:path.join(here,'dist-integrated'),emptyOutDir:true,sourcemap:false},
  publicDir:false,
  css:{postcss:here}
});
