import {Terminal} from '@xterm/xterm';
import {FitAddon} from '@xterm/addon-fit';
import RFB from '@novnc/novnc';
import '@xterm/xterm/css/xterm.css';
import './style.css';
import {issueTicket,socketSpec} from './protocol.js';
const $=id=>document.getElementById(id), screen=$('screen'), status=$('status');
let ws,term,rfb,observer,connecting=false,epoch=0,timer=null,started=null;
function updateTimer(){const seconds=started===null?0:Math.floor((performance.now()-started)/1000); $('duration').textContent=`Connection elapsed (local display): ${seconds}s`;}
function startTimer(){started=performance.now();updateTimer();timer=setInterval(updateTimer,1000);}
function stopTimer(){if(timer!==null)clearInterval(timer);timer=null;updateTimer();started=null;}
function cleanup(){
  stopTimer();epoch++; if(observer)observer.disconnect(); observer=null;
  if(rfb){const old=rfb;rfb=null;old.disconnect();}
  if(ws){const old=ws;ws=null;old.close();}
  if(term){term.dispose();term=null;}
  screen.replaceChildren(); connecting=false; $('disconnect').disabled=true; $('special').disabled=true;
}
function end(message){cleanup();status.textContent=message;}
$('connect').addEventListener('submit',async event=>{
  event.preventDefault(); if(connecting||ws||rfb)return;
  started=null;updateTimer();connecting=true;const current=++epoch; $('disconnect').disabled=false;status.textContent='Authorizing…';
  const method=$('method').value;
  try{
    const csrf=document.querySelector('meta[name=csrf-token]')?.content;
    if(!csrf)throw new Error('Backend CSRF token unavailable');
    const ticket=await issueTicket($('vm').value.trim(),method,fetch,csrf); if(current!==epoch)return;
    const spec=socketSpec(location.origin,method,ticket);
    if(method==='vnc'){
      rfb=new RFB(screen,spec.url,{shared:true,wsProtocols:spec.protocols});
      rfb.scaleViewport=true;rfb.resizeSession=true;
      rfb.addEventListener('connect',()=>{if(current===epoch){connecting=false;status.textContent='VNC connected';startTimer();$('special').disabled=false;}});
      rfb.addEventListener('disconnect',()=>{if(current===epoch)end('VNC disconnected');});
      rfb.addEventListener('credentialsrequired',()=>{if(current===epoch)end('VNC requires an approved credential flow');});
      rfb.addEventListener('serververification',()=>{if(current===epoch)end('VNC server verification required');});
      rfb.addEventListener('securityfailure',()=>{if(current===epoch)end('VNC security negotiation failed');});
    }else{
      term=new Terminal({cursorBlink:true,scrollback:500}); const fit=new FitAddon();term.loadAddon(fit);term.open(screen);fit.fit();
      ws=new WebSocket(spec.url,spec.protocols);ws.binaryType='arraybuffer';
      const resize=()=>{if(ws?.readyState===WebSocket.OPEN)ws.send(JSON.stringify({cols:Math.min(500,term.cols),rows:Math.min(500,term.rows)}));};
      term.onData(data=>{if(ws?.readyState===WebSocket.OPEN)ws.send(new TextEncoder().encode(data));});
      term.onResize(resize);
      observer=new ResizeObserver(()=>{if(term)fit.fit();});observer.observe(screen);
      ws.onopen=()=>{if(current===epoch){connecting=false;status.textContent='SSH connected';startTimer();resize();term.focus();}};
      ws.onmessage=e=>{if(current===epoch&&e.data instanceof ArrayBuffer)term.write(new Uint8Array(e.data));};
      ws.onclose=()=>{if(current===epoch)end('SSH disconnected');};
      ws.onerror=()=>{if(current===epoch)end('SSH transport failed');};
    }
  }catch{if(current===epoch)end('Connection denied or unavailable');}
});
$('disconnect').onclick=()=>end('Disconnected');
$('fullscreen').onclick=()=>{if(document.fullscreenElement)document.exitFullscreen().catch(()=>{});else screen.requestFullscreen().catch(()=>{});};
$('special').onclick=()=>rfb?.sendCtrlAltDel();
window.addEventListener('pagehide',cleanup);
