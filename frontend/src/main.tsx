import React from 'react';
import {createRoot} from 'react-dom/client';
import {QueryClient,QueryClientProvider} from '@tanstack/react-query';
import {AuthProvider} from './auth/Auth';
import {App} from './App';
import {MOCK_MODE} from './services/api';
import './styles.css';
const q=new QueryClient({defaultOptions:{queries:{retry:1,refetchOnWindowFocus:false,gcTime:60000},mutations:{retry:0}}});
async function start(){if(MOCK_MODE){const {worker}=await import('./mocks/browser');await worker.start({quiet:true,onUnhandledRequest:'bypass',serviceWorker:{url:'/mockServiceWorker.js'}});}else if('serviceWorker'in navigator){const regs=await navigator.serviceWorker.getRegistrations();await Promise.all(regs.filter(r=>r.active?.scriptURL.endsWith('/mockServiceWorker.js')||r.waiting?.scriptURL.endsWith('/mockServiceWorker.js')).map(r=>r.unregister()));if(navigator.serviceWorker.controller?.scriptURL.endsWith('/mockServiceWorker.js')){window.location.reload();return;}}createRoot(document.getElementById('root')!).render(<QueryClientProvider client={q}><AuthProvider><App/></AuthProvider></QueryClientProvider>);}
start().catch(()=>{const root=document.getElementById('root');if(root)root.textContent='Unable to initialize cloud portal. In mock development, run npm run mock:init and reload. Check server connectivity.';});
