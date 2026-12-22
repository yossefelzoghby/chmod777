import {test,expect} from 'vitest';
import {handleMock} from '../src/mocks/server';
test('synthetic email verification and one-use reset; credentials change in service',async()=>{
 const request=(path:string,body:unknown,headers:Record<string,string>={})=>handleMock('POST','/api/v1'+path,body,headers);
 const user={username:'unit-new',email:'unit-new@example.test',password:'SyntheticPassword!1'};
 const reg=await request('/auth/register',user);expect(reg.status).toBe(201);
 const token=(reg.body.data as {token:string}).token;
 expect((await request('/auth/register',user)).status).toBe(409);
 expect((await request('/auth/login',{username:user.username,password:user.password})).body.error?.code).toBe('EMAIL_UNVERIFIED');
 expect((await request('/auth/verify',{token})).status).toBe(200);
 expect((await request('/auth/verify',{token})).status).toBe(422);
 const login=await request('/auth/login',{username:user.username,password:user.password});expect(login.status).toBe(200);
 const headers={'x-csrf-token':(login.body.data as {account:{csrf_token:string}}).account.csrf_token};
 expect((await request('/auth/password',{current_password:user.password,new_password:'SyntheticPassword!2'},headers)).status).toBe(200);
 expect((await request('/auth/login',{username:user.username,password:user.password})).status).toBe(401);
 const reset=await request('/auth/reset',{email:user.email});const resetToken=(reset.body.data as {token:string}).token;
 expect((await request('/auth/reset/confirm',{token:resetToken,password:'SyntheticPassword!3'})).status).toBe(200);
 expect((await request('/auth/reset/confirm',{token:resetToken,password:'SyntheticPassword!4'})).status).toBe(422);
 expect((await request('/auth/login',{username:user.username,password:'SyntheticPassword!3'})).status).toBe(200);
});
test('idempotent allocation and server pagination, unauthorized administrative mutation',async()=>{
 const login=await handleMock('POST','/api/v1/auth/login',{username:'alice',password:'DemoCloud!2026'});
 const headers={'x-csrf-token':(login.body.data as {account:{csrf_token:string}}).account.csrf_token,'idempotency-key':'duplicate-fixture-key'};
 const cfg={name:'unit-idempotent',os_id:'ubuntu',vcpu:2,ram_mib:4096,disk_gib:40,hostname:'unit-idempotent',guest_username:'guest',password:'synthetic123',network:'private-default',connection:'both'};
 const a=await handleMock('POST','/api/v1/vms',cfg,headers),b=await handleMock('POST','/api/v1/vms',cfg,headers);
 expect(a.status).toBe(202);expect(b.body.data).toEqual(a.body.data);
 const list=await handleMock('GET','/api/v1/vms?page=1&page_size=1&search=unit-idempotent');expect(list.body.data).toMatchObject({total:1,page:1,page_size:1});
 expect((await handleMock('POST','/api/v1/admin/maintenance',{enabled:true,reason:'test'},headers)).status).toBe(403);
});
