import type {VMConfig,ContainerConfig,OS,Pricing,Estimate,Kind} from '../types';
export const safeName=(s:string)=>typeof s==='string'&&/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,62}$/.test(s);
const integer=(n:number,min:number,max:number)=>Number.isInteger(n)&&n>=min&&n<=max;
export function validateVM(v:VMConfig,os?:OS):string[] {
 const errors:string[]=[];
 if(!safeName(v.name))errors.push('Name: 1–63 letters, numbers, dots, underscores or hyphens.');
 if(!/^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$/.test(v.hostname))errors.push('Enter a valid hostname.');
 if(!/^[a-zA-Z][a-zA-Z0-9_-]{0,31}$/.test(v.guest_username))errors.push('Enter a valid guest username.');
 if(!os||!os.available)errors.push('Select an available operating system.');
 if(!integer(v.vcpu,os?.min_cpu||1,128))errors.push('vCPU allocation is outside the allowed range.');
 if(!integer(v.ram_mib,os?.min_ram_mib||512,262144))errors.push('RAM allocation is outside the allowed range.');
 if(!integer(v.disk_gib,os?.min_disk_gib||8,4096))errors.push('Disk allocation is outside the allowed range.');
 if(!v.network)errors.push('Select an approved network.');
 if(!['ssh','vnc','both'].includes(v.connection)||(os&&((v.connection!=='vnc'&&!os.ssh)||(v.connection!=='ssh'&&!os.vnc))))errors.push('Select a supported console.');
 if(v.ssh_public_key&&!/^(ssh-(ed25519|rsa)|ecdsa-sha2-nistp(256|384|521)) [A-Za-z0-9+/=]+(?: [^\r\n]*)?$/.test(v.ssh_public_key))errors.push('Enter an SSH public key, not a private key.');
 if(os?.guest_password_mode==='automatic'){
  if(os.id==='win11'){
   if(!/^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,13}[a-zA-Z0-9])?$/.test(v.hostname)||/^\d+$/.test(v.hostname))errors.push('Windows hostname must be 1–15 characters and not all digits.');
   if(!/^[a-zA-Z][a-zA-Z0-9_-]{0,19}$/.test(v.guest_username)||['administrator','admin','guest','defaultaccount','wdagutilityaccount','system','root'].includes(v.guest_username.toLowerCase()))errors.push('Choose a valid Windows guest username.');
   if(typeof v.password!=='string'||!/^[ -~]{12,64}$/.test(v.password)||!/[A-Z]/.test(v.password)||!/[a-z]/.test(v.password)||!/[0-9]/.test(v.password)||!/[!-\/:-@\[-`{-~]/.test(v.password)||v.password.toLowerCase().includes(v.guest_username.toLowerCase()))errors.push('Windows password: 12–64 printable ASCII characters, including uppercase, lowercase, number and symbol; omit the username.');
  }else if(typeof v.password!=='string'||[...v.password].length<12||new TextEncoder().encode(v.password).length>128||/[\u0000-\u001f\u007f-\u009f]/.test(v.password))errors.push('Choose a guest password of at least 12 characters and at most 128 UTF-8 bytes, without control characters.');
 }else if(v.password&&(typeof v.password!=='string'||v.password.length<8))errors.push('Guest password must contain at least 8 characters.');
 if(os?.guest_password_mode&&os.guest_password_mode!=='automatic'&&v.password)errors.push('This template cannot provision a custom guest password from the website.');
 if(v.ssh_public_key&&!os?.ssh)errors.push('SSH public key is not supported by this template.');
 if(v.network!=='isolated-offline'&&!v.password&&!v.ssh_public_key)errors.push('Supply a guest password or SSH public key.');
 return errors;
}
export function validateContainer(v:ContainerConfig):string[]{const e:string[]=[];if(!safeName(v.name))e.push('Invalid container name.');if(!['existing','registry','build'].includes(v.source)||typeof v.image!=='string'||!v.image.trim()||!/^[a-zA-Z0-9][a-zA-Z0-9._/:@-]{0,254}$/.test(v.image))e.push('Select a valid image.');if(v.source==='build'&&!v.dockerfile_id)e.push('Select a Dockerfile.');if(!Number.isFinite(v.cpu)||v.cpu<0.25||v.cpu>64)e.push('CPU must be between 0.25 and 64.');if(!integer(v.ram_mib,128,131072)||!integer(v.disk_gib,1,2048))e.push('Invalid memory or storage allocation.');if(!v.network)e.push('Select an approved network.');if(v.ports.some(p=>!/^\d{1,5}\/(tcp|udp)$/.test(p)||Number(p.split('/')[0])<1||Number(p.split('/')[0])>65535))e.push('Ports must be guest ports, e.g. 8080/tcp.');if(v.environment.some(x=>!/^[_A-Za-z][_A-Za-z0-9]*$/.test(x.name)))e.push('Invalid environment variable name.');if(v.volume&&!safeName(v.volume))e.push('Volume must be an approved logical name, not a path.');return e;}
export function parseVMConfig(text:string):VMConfig {if(new TextEncoder().encode(text).length>65536)throw Error('Configuration exceeds 64 KiB.');const v=JSON.parse(text);if(!v||typeof v!=='object'||Array.isArray(v))throw Error('Expected a JSON object.');const allowed=['name','os_id','vcpu','ram_mib','disk_gib','hostname','guest_username','network','connection'];if(Object.keys(v).some(k=>!allowed.includes(k)))throw Error('Unsupported fields. Secrets and host paths are not permitted in uploaded configurations.');for(const k of allowed)if(typeof v[k]!==(['vcpu','ram_mib','disk_gib'].includes(k)?'number':'string'))throw Error(`Invalid or missing field: ${k}`);return v as VMConfig;}
export function estimate(p:Pricing,kind:Kind,cpu:number,ram_mib:number,disk_gib:number,balance:number):Estimate {const r=p[kind];const cpu_cost=cpu*r.cpu,ram_cost=ram_mib/1024*r.ram,disk_cost=disk_gib*r.disk;const hourly=cpu_cost+ram_cost+disk_cost;return {version:p.version,cpu_cost,ram_cost,disk_cost,hourly,daily:hourly*24,monthly:hourly*730,balance,affordable_hours:hourly>0?balance/hourly:null,stopped_hourly:p.stopped_storage?disk_cost:0,paused_hourly:p.paused_compute?hourly:disk_cost};}
export const csvCell=(v:unknown)=>{let s=String(v??'');if(/^[\s\uFEFF]*[=+\-@]|^[\t\r\n]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"';};
export const csv=(rows:unknown[][])=>rows.map(r=>r.map(csvCell).join(',')).join('\r\n');
export function consoleURL(endpoint:string,origin:string,fixture=false){if(!endpoint.startsWith('/')||endpoint.startsWith('//')||endpoint.includes('\\'))throw Error('Unapproved console destination.');const u=new URL(endpoint,origin);const base=new URL(origin);if(u.origin!==base.origin||u.search||u.hash||!(fixture?u.pathname.startsWith('/__fixture/'):u.pathname.startsWith('/api/v1/console/')))throw Error('Unapproved console destination.');if(base.protocol!=='https:'&&!(fixture&&['localhost','127.0.0.1'].includes(base.hostname)))throw Error('Secure HTTPS is required for real consoles.');u.protocol=base.protocol==='https:'?'wss:':'ws:';return u.toString();}
