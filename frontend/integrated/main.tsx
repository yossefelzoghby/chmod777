import {createRoot} from 'react-dom/client';
import {useEffect,useRef,useState} from 'react';
import {Cloud as CloudIcon,Server,Disc,Monitor,Wallet,Clock,Box,RefreshCw,Plus,Menu} from 'lucide-react';
import RFB from '@novnc/novnc/lib/rfb.js';
import {Badge,Button,Loading,Message,Page,Panel,Stat} from '../src/components/ui';
import '../src/styles.css';
import './live.css';

type Template={id:string;name:string;version:string;firmware:string;available:boolean;reason:string;minimum:{vcpu:number;ram_mib:number;disk_gib:number}};
type VM={id:string;name:string;os_id:string;os_name:string;state:string;cpu:number;ram_mib:number;disk_gib:number;runtime_seconds:number;cost_ct:number;rate_ct_hour:number;connected:boolean;error:string};
type Data={vm:VM|null;catalog:Template[];host:{kvm:boolean;free_gib:number;memory_mib:number;podman:string;podman_image_count:number|null};wallet:{credits:number;spent:number;session_seconds:number}};
const pages=[['Overview','overview',Server],['Virtual machines','vms',Monitor],['OS catalog','catalog',Disc],['Containers','containers',Box],['Usage & CloudTokens','usage',Wallet]] as const;
const seconds=(s:number)=>[Math.floor(s/3600),Math.floor(s/60)%60,s%60].map(n=>String(n).padStart(2,'0')).join(':');
const ct=(n:number)=>n.toFixed(4)+' CT';

async function api<T>(path:string,method='GET',body?:object):Promise<T>{
  const response=await fetch('/api'+path,{method,credentials:'same-origin',cache:'no-store',
    headers:body?{'Content-Type':'application/json'}:undefined,
    body:body?JSON.stringify(body):undefined});
  const data=await response.json().catch(()=>null);
  if(!response.ok)throw Error(data?.error||'Request failed ('+response.status+').');
  return data as T;
}
function Vnc({vm,close}:{vm:VM;close:()=>void}){
  const surface=useRef<HTMLDivElement>(null);
  const client=useRef<any>(null);
  const [status,setStatus]=useState('Connecting...');
  const [ready,setReady]=useState(false);
  const [retry,setRetry]=useState(0);
  useEffect(()=>{
    let live=true, instance:any, timeout:number|undefined;
    setReady(false);setStatus('Connecting...');
    async function go(){
      try{
        const {ticket}=await api<{ticket:string}>('/vm/'+vm.id+'/ticket','POST');
        if(!live||!surface.current)return;
        const url='ws://'+location.host+'/api/vm/'+vm.id+'/vnc';
        // noVNC owns the WebSocket handshake; this was confirmed on the real Ubuntu pilot.
        instance=new RFB(surface.current,url,{shared:false,wsProtocols:['binary','ticket.'+ticket]} as any);
        client.current=instance;instance.scaleViewport=true;instance.resizeSession=false;
        instance.addEventListener('connect',()=>{if(!live)return;clearTimeout(timeout);setStatus('Connected to real VM');setReady(true)});
        instance.addEventListener('disconnect',()=>{if(!live)return;clearTimeout(timeout);setStatus('Disconnected');setReady(false)});
        instance.addEventListener('securityfailure',()=>{if(live)setStatus('VNC security negotiation failed')});
        timeout=window.setTimeout(()=>{if(live){instance.disconnect();setStatus('Connection timed out. Reconnect.')}},18000);
      }catch(e){if(live)setStatus(e instanceof Error?e.message:'Connection failed');}
    }
    void go();
    return()=>{live=false;clearTimeout(timeout);instance?.disconnect();client.current=null;};
  },[vm.id,retry]);
  return <Panel title={vm.name+' — Live VNC'} subtitle={status} action={<Badge tone={ready?'green':'amber'}>{ready?'Connected':'Console'}</Badge>}>
    <div className="actions wrap live-console-tools">
      <Button variant="secondary" onClick={()=>surface.current?.requestFullscreen().catch(()=>{})}>Fullscreen</Button>
      <Button variant="secondary" disabled={!ready} onClick={()=>client.current?.sendCtrlAltDel()}>Ctrl Alt Del</Button>
      <Button variant="secondary" onClick={()=>setRetry(n=>n+1)}>Reconnect</Button>
      <Button variant="danger" onClick={close}>Disconnect</Button>
    </div>
    <div ref={surface} className="live-console" aria-label="VM graphical console"/>
  </Panel>
}

function App(){
  const [data,setData]=useState<Data|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState('');
  const [page,setPage]=useState('overview'),[drawer,setDrawer]=useState(false);
  const [selected,setSelected]=useState('ubuntu'),[name,setName]=useState('Ubuntu-VM');
  const [consoleId,setConsoleId]=useState('');
  const [booting,setBooting]=useState(true);
  const active=useRef(true);
  useEffect(()=>{
    active.current=true;
    let timer:number|undefined;
    async function init(){
      try{
        const token=location.hash.slice(1);
        if(/^[A-Za-z0-9_-]{43}$/.test(token)){
          history.replaceState(null,'',location.pathname);
          await api('/login','POST',{token});
        }
        const d=await api<Data>('/overview');
        if(!active.current)return;
        setData(d);setError('');
        async function poll(){
          try{const fresh=await api<Data>('/overview');if(active.current)setData(fresh)}
          catch(e){if(active.current)setError(e instanceof Error?e.message:'Lost connection')}
          if(active.current)timer=window.setTimeout(poll,1500);
        }
        timer=window.setTimeout(poll,1500);
      }catch(e){if(active.current)setError(e instanceof Error?e.message:'Initialization failed')}
      finally{if(active.current)setBooting(false)}
    }
    void init();
    return()=>{active.current=false;clearInterval(timer)};
  },[]);
  async function perform(label:string,path:string,body?:object){
    if(busy)return;
    setBusy(label);setError('');
    try{const next=await api<Data>(path,'POST',body);setData(next);return next}
    catch(e){setError(e instanceof Error?e.message:'Operation failed');}
    finally{setBusy('')}
  }
  const vm=data?.vm, template=data?.catalog.find(t=>t.id===selected);
  const buttonBusy=Boolean(busy);
  if(booting)return <div className="boot"><Loading/></div>;
  if(!data)return <main className="live-login"><CloudIcon size={44}/><h1>Project Cloud</h1><p>Local operator workspace</p><Message error={error}/><p className="muted">Open Start-Integrated-Cloud.cmd to create a new authorized browser session.</p><Button onClick={()=>location.reload()}>Retry</Button></main>;
  const nav=(next:string)=>{setPage(next);setDrawer(false);if(next!=='vms')setConsoleId('')};
  function vmActions(){
    if(!vm)return null;
    return <div className="actions wrap">
      {vm.state==='stopped'?<Button disabled={buttonBusy||vm.connected} onClick={()=>void perform('Starting VM','/vm/'+vm.id+'/start')}>Start VM</Button>:<>
        <Button disabled={buttonBusy} onClick={()=>{nav('vms');setConsoleId(vm.id)}}>Open VNC</Button>
        <Button variant="danger" disabled={buttonBusy} onClick={()=>{if(confirm('Power off this VM? Unsaved guest work may be lost.')){setConsoleId('');void perform('Powering off','/vm/'+vm.id+'/stop')}}}>Power off</Button>
      </>}
      {vm.state==='stopped'&&<Button variant="danger" disabled={buttonBusy||vm.connected} onClick={()=>{if(confirm('Delete this VM and its temporary disk changes?'))void perform('Deleting VM','/vm/'+vm.id+'/delete')}}>Delete VM</Button>}
    </div>;
  }
  return <div className="app-shell live-shell">
    <aside className={'sidebar '+(drawer?'open':'')}>
      <div className="brand"><span className="brand-icon"><CloudIcon size={22}/></span><span>chmod777<small>PROJECT CLOUD</small></span></div>
      <div className="workspace"><span className="avatar">OP</span><div><b>Local operator</b><small>Real KVM workspace</small></div></div>
      <nav aria-label="Main navigation"><div className="nav-group"><span>Workspace</span>{pages.map(([label,id,Icon])=><a href={'#'+id} key={id} onClick={e=>{e.preventDefault();nav(id)}} className={page===id?'active':''}><Icon size={17}/>{label}</a>)}</div></nav>
      <div className="sidebar-footer">Local development<small>Single operator</small></div>
    </aside>
    {drawer&&<div className="mobile-overlay" onClick={()=>setDrawer(false)}/>}
    <section className="main-area">
      <header className="topbar"><Button variant="ghost" className="mobile-menu" aria-label="Open menu" onClick={()=>setDrawer(true)}><Menu size={20}/></Button><b>Project Cloud / {pages.find(p=>p[1]===page)?.[0]}</b><div className="top-actions"><Badge tone="green">Live runtime</Badge><Button variant="ghost" aria-label="Refresh" onClick={()=>void api<Data>('/overview').then(setData).catch(e=>setError(e.message))}><RefreshCw size={17}/></Button></div></header>
      <div className="live-banner">Local real VM mode · One operator · Guest network disabled · Disk changes retained only until launcher exits</div>
      <main className="content">
        <Message error={error} notice={busy?busy+'... please wait.':undefined}/>
        {page==='overview'&&<Page title="Overview" description="Monitor and control your real laptop-hosted virtual machines." actions={<Button onClick={()=>nav('vms')}><Plus size={17}/> Virtual machines</Button>}>
          <div className="stats-grid"><Stat title="KVM acceleration" value={data.host.kvm?'Ready':'Unavailable'} detail="Host virtualization" icon={<Server size={18}/>}/><Stat title="Free storage" value={data.host.free_gib.toFixed(1)+' GiB'} detail="Minimum free disk across host storage" icon={<Disc size={18}/>}/><Stat title="Running VMs" value={vm?.state==='running'?1:0} detail="One VM maximum" icon={<Monitor size={18}/>}/><Stat title="CloudTokens" value={ct(data.wallet.credits)} detail="Simulated session balance" icon={<Wallet size={18}/>}/></div>
          <Panel title="Virtual machine" subtitle="Actual QEMU process state">{vm?<div className="between live-wrap"><div><h3>{vm.name}</h3><p className="muted">{vm.os_name} · {vm.cpu} CPU · {vm.ram_mib/1024} GiB RAM</p><Badge>{vm.state}</Badge></div>{vmActions()}</div>:<div className="empty"><Monitor size={36}/><p>No VM has been created.</p><Button onClick={()=>nav('vms')}>Create VM</Button></div>}</Panel>
          <Panel title="Runtime services"><div className="live-service"><span>VNC console</span><Badge tone="green">Integrated</Badge></div><div className="live-service"><span>SSH</span><Badge tone="amber">Guest network and keys pending</Badge></div><div className="live-service"><span>Rootless Podman</span><Badge tone={data.host.podman==='Rootless available'?'green':'amber'}>{data.host.podman}</Badge></div></Panel>
        </Page>}
        {page==='vms'&&<Page title="Virtual machines" description="Create and manage real isolated guests from verified local master images.">
          {!vm?<Panel title="Create a virtual machine" subtitle="The existing OS master remains read-only. No installation image is downloaded.">
            <form className="live-form" onSubmit={async e=>{e.preventDefault();const d=await perform('Verifying master and starting QEMU','/vm',{os_id:selected,name});if(d?.vm?.state==='running')setConsoleId(d.vm.id)}}>
              <label>VM name<input required maxLength={40} value={name} onChange={e=>setName(e.target.value)} disabled={buttonBusy}/></label>
              <label>Operating system<select value={selected} onChange={e=>setSelected(e.target.value)} disabled={buttonBusy}>{data.catalog.map(t=><option key={t.id} value={t.id} disabled={!t.available}>{t.name}{!t.available?' (pending)':''}</option>)}</select></label>
              {template&&<div className="live-profile"><Badge tone={template.available?'green':'amber'}>{template.available?'Available for local boot':template.reason}</Badge><p>{template.version} · {template.minimum.vcpu} vCPU · {template.minimum.ram_mib/1024} GiB RAM · {template.firmware.toUpperCase()}</p><small>Disk allocation follows the verified master. A sparse overlay stores only guest changes.</small></div>}
              <Button disabled={buttonBusy||!template?.available||!data.host.kvm} type="submit">{buttonBusy?'Working...':'Create and start VM'}</Button>
            </form>
          </Panel>:<Panel title={vm.name} subtitle={vm.os_name+' · real QEMU/KVM'} action={<Badge>{vm.state}</Badge>}>
            <div className="live-specs"><div><small>CPU</small><b>{vm.cpu} vCPU</b></div><div><small>Memory</small><b>{vm.ram_mib/1024} GiB</b></div><div><small>Virtual disk</small><b>{vm.disk_gib} GiB</b></div><div><small>Runtime</small><b>{seconds(vm.runtime_seconds)}</b></div><div><small>Usage cost</small><b>{ct(vm.cost_ct)}</b></div></div>
            <Message error={vm.error}/>{vmActions()}
          </Panel>}
          {vm?.state==='running'&&consoleId===vm.id&&<Vnc key={vm.id} vm={vm} close={()=>setConsoleId('')}/>}
        </Page>}
        {page==='catalog'&&<Page title="Operating system catalog" description="Images are registered from your existing WSL storage. Windows 10 and both Windows Server editions are excluded.">
          <div className="live-catalog">{data.catalog.map(t=><Panel key={t.id} title={t.name} subtitle={t.version} action={<Badge tone={t.available?'green':'amber'}>{t.available?'Boot available':'Pending'}</Badge>}><p className="muted">{t.minimum.vcpu} CPU · {t.minimum.ram_mib/1024} GiB RAM · {t.firmware?.toUpperCase()}</p>{t.reason&&<p className="muted">{t.reason}</p>}<Button variant="secondary" disabled={!t.available||!!vm} onClick={()=>{setSelected(t.id);setName(t.name.replace(/[^A-Za-z0-9 -]/g,'').slice(0,32)+'-VM');nav('vms')}}>Create VM</Button></Panel>)}</div>
        </Page>}
        {page==='containers'&&<Page title="Containers & images" description="Rootless Podman host status. Container lifecycle integration is still pending."><Panel title="Podman runtime"><Badge tone={data.host.podman==='Rootless available'?'green':'amber'}>{data.host.podman}</Badge><p className="mt muted">Existing local images {data.host.podman_image_count??'unavailable'}. The previous laptop report found no available rootless runtime. No simulated containers are shown.</p></Panel></Page>}
        {page==='usage'&&<Page title="Usage & CloudTokens" description="Estimated local VM charges based on actual observed elapsed time and the project billing policy. Credits are fictional."><div className="stats-grid"><Stat title="Remaining credits" value={ct(data.wallet.credits)} detail="Initial allocation 1,000 CT" icon={<Wallet size={18}/>}/><Stat title="Estimated spend" value={ct(data.wallet.spent)} detail="Current launcher session" icon={<Disc size={18}/>}/><Stat title="Session duration" value={seconds(data.wallet.session_seconds)} detail="Time since local service started" icon={<Clock size={18}/>}/></div><Panel title="Resource usage">{vm?<><p>{vm.name} · {seconds(vm.runtime_seconds)} running · {ct(vm.rate_ct_hour)}/hour in current state</p><p className="muted">Stopped VMs accrue allocated storage charges. This preview resets when the launcher exits.</p></>:<p className="muted">No current VM.</p>}</Panel></Page>}
      </main>
    </section>
  </div>
}
createRoot(document.getElementById('root')!).render(<App/>);
