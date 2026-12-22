import { http, HttpResponse, delay } from 'msw';
import { setupWorker } from 'msw/browser';
import { handleMock } from './server';
export const worker=setupWorker(http.all('/api/v1/*',async ({request})=>{await delay(180);const body=request.method==='GET'?undefined:await request.json().catch(()=>undefined);const result=await handleMock(request.method,request.url,body,Object.fromEntries(request.headers.entries())).catch(()=>({status:422,body:{error:{code:'VALIDATION',message:'Invalid mock request.'},request_id:crypto.randomUUID()}}));return HttpResponse.json(result.body,{status:result.status,headers:{'Cache-Control':'no-store'}});}));
