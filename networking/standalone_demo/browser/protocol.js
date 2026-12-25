export function validateVm(vm, method) {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(vm) || !['ssh','vnc'].includes(method)) throw new Error('Invalid VM or method');
  return {vm_id:vm,method};
}
export function socketSpec(origin, method, ticket) {
  const base=new URL(origin);
  if(base.protocol!=='https:' && !(base.protocol==='http:' && base.hostname==='127.0.0.1')) throw new Error('Secure origin required');
  validateVm(ticket.session_id, method);
  if(!/^[A-Za-z0-9_-]{43}$/.test(ticket.ticket)) throw new Error('Invalid ticket');
  const url=new URL(`/api/v1/console/connect/${method}/${ticket.session_id}`,base);
  url.protocol=base.protocol==='https:'?'wss:':'ws:';
  return {url:url.href,protocols:['binary',`ticket.${ticket.ticket}`]};
}
export async function issueTicket(vm,method,fetcher=fetch,csrfToken=null){
  const headers={'Content-Type':'application/json'};
  if(csrfToken!==null){if(typeof csrfToken!=='string'||!csrfToken||/[\r\n]/.test(csrfToken))throw new Error('Invalid CSRF token');headers['X-CSRF-Token']=csrfToken;}
  const response=await fetcher('/api/v1/console/sessions',{method:'POST',credentials:'same-origin',cache:'no-store',redirect:'error',headers,body:JSON.stringify(validateVm(vm,method))});
  if(!response.ok) throw new Error('Authorization or guest availability denied');
  const body=await response.json(); return body.data??body;
}
