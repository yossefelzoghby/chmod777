import {test} from 'node:test';import assert from 'node:assert/strict';import {validateVm,socketSpec,issueTicket} from './protocol.js';
const id='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',ticket={session_id:id,ticket:'a'.repeat(43)};
test('scope only VM and method',()=>assert.deepEqual(validateVm(id,'ssh'),{vm_id:id,method:'ssh'}));
test('reject target and method injection',()=>{assert.throws(()=>validateVm('127.0.0.1','ssh'));assert.throws(()=>validateVm(id,'../vnc'));});
test('secure URL with header ticket, no query',()=>{const s=socketSpec('https://lab.example','vnc',ticket);assert.equal(s.url,`wss://lab.example/api/v1/console/connect/vnc/${id}`);assert.deepEqual(s.protocols,['binary','ticket.'+ticket.ticket]);});
test('reject insecure remote origin and bad token',()=>{assert.throws(()=>socketSpec('http://lab.example','ssh',ticket));assert.throws(()=>socketSpec('https://lab.example','ssh',{...ticket,ticket:'bad'}));});
test('same-origin authenticated POST',async()=>{assert.deepEqual(await issueTicket(id,'ssh',async(url,opt)=>{assert.equal(url,'/api/v1/console/sessions');assert.equal(opt.credentials,'same-origin');assert.deepEqual(JSON.parse(opt.body),{vm_id:id,method:'ssh'});return {ok:true,json:async()=>ticket};}),ticket);});
test('no connection after denied authorization',async()=>{await assert.rejects(issueTicket(id,'vnc',async()=>({ok:false})));});

test('CSRF token transmitted only as header',async()=>{await issueTicket(id,'ssh',async(url,opt)=>{assert.equal(opt.headers['X-CSRF-Token'],'fixture-csrf');assert(!url.includes('fixture-csrf'));assert(!opt.body.includes('fixture-csrf'));return {ok:true,json:async()=>ticket};},'fixture-csrf');});
test('reject malformed CSRF token',async()=>{await assert.rejects(issueTicket(id,'ssh',async()=>{assert.fail('fetch must not run');},'bad\nvalue'));});
