import {useState,lazy,Suspense} from 'react';
const DockerEditor=lazy(()=>import('./DockerEditor'));
import {FileCode,Plus,Upload,Download,Search} from 'lucide-react';
import {cloud} from '../services/api';
import {useData,useOperation} from '../hooks/data';
import {Page,Panel,Button,Field,Message,QueryView,Badge,DataTable,Modal,date,Busy} from '../components/ui';
import {navigate} from '../layouts/navigation';
import type {Dockerfile,RegistryResult,ImageRecord} from '../types';
import {download} from './Wizards';

export function DockerfilesPage(){const q=useData(['dockerfiles'],cloud.dockerfiles);const op=useOperation();const [selected,setSelected]=useState<Dockerfile|null>(null),[path,setPath]=useState('app/Dockerfile'),[content,setContent]=useState('FROM alpine:3.20\nCMD ["echo", "hello"]\n'),[build,setBuild]=useState(false),[context,setContext]=useState<{name:string;size:number}|null>(null),[name,setName]=useState('my-app'),[tag,setTag]=useState('latest'),[del,setDel]=useState(''),[err,setErr]=useState('');function open(f:Dockerfile){setSelected(f);setPath(f.path);setContent(f.content);setErr('');}async function save(){if(!/^([\w.-]+\/)*(Dockerfile|Containerfile)$/.test(path)||path.split('/').some(x=>x==='..'||x==='.')||content.length>65536){setErr('Use an authorized relative Dockerfile/Containerfile path, 64 KiB maximum.');return;}const result=await op.run(()=>cloud.saveFile({file_id:selected?.file_id,path,content}),'Dockerfile saved by API.');if(result)open(result);}return <Page title="Dockerfiles" description="Build OCI images using Docker-compatible syntax and rootless Podman. Trust and scan policy is server-controlled." actions={<Button onClick={()=>{setSelected(null);setPath('app/Dockerfile');setContent('FROM alpine:3.20\n');}}><Plus size={17}/> New Dockerfile</Button>}><Message error={err||op.error} notice={op.notice}/><div className="wizard-grid reverse"><Panel title="Workspace files"><QueryView query={q}>{d=>d.length?<div className="file-list">{d.map(f=><div key={f.file_id}><button onClick={()=>open(f)}><FileCode size={17}/>{f.path}</button><Button variant="ghost" onClick={()=>setDel(f.file_id)}>Delete</Button></div>)}</div>:<p>No saved files.</p>}</QueryView></Panel><Panel title="Dockerfile editor"><Field label="Relative workspace path"><input value={path} onChange={e=>setPath(e.target.value)}/></Field><div className="actions wrap mt"><label className="upload inline"><Upload size={15}/> Import file<input aria-label="Import Dockerfile" type="file" onChange={async e=>{const f=e.target.files?.[0];if(f){if(f.size>65536)setErr('File exceeds 64 KiB.');else{setContent(await f.text());setErr('');}}e.target.value='';}}/></label><Button variant="secondary" onClick={()=>download('Dockerfile',content,'text/plain')}><Download size={16}/> Export</Button></div><div className="editor"><Suspense fallback={<p role="status">Loading editor…</p>}><DockerEditor value={content} onChange={setContent}/></Suspense></div><div className="actions end"><Button variant="secondary" disabled={op.busy} onClick={()=>void save()}>Save</Button><Button disabled={op.busy||!selected||selected.content!==content||selected.path!==path} onClick={()=>setBuild(true)}>Build image</Button></div><p className="muted">Build context is validated and simulated locally. No archive is extracted or commands executed.</p></Panel></div>{build&&selected&&<Modal title="Build image" close={()=>setBuild(false)}><Message error={op.error}/><div className="form-stack"><Field label="Build context archive (optional)"><input type="file" accept=".zip,.tar,.tar.gz" onChange={e=>{const file=e.target.files?.[0];if(!file){setContext(null);return;}if(!/\.(zip|tar|tar\.gz)$/i.test(file.name)||file.size<1||file.size>10*1024*1024){setErr('Choose a nonempty ZIP/TAR archive up to 10 MiB.');setContext(null);e.target.value='';return;}setErr('');setContext({name:file.name,size:file.size});}}/></Field>{err&&<Message error={err}/>}<Field label="Image name"><input value={name} onChange={e=>setName(e.target.value)}/></Field><Field label="Tag"><input value={tag} onChange={e=>setTag(e.target.value)}/></Field><Button disabled={op.busy} onClick={async()=>{const r=await op.run(()=>cloud.build({file_id:selected.file_id,name,tag,context}),'Build queued. Check job progress and scan status.');if(r)setBuild(false);}}>Submit build job</Button></div></Modal>}{del&&<Modal title="Delete Dockerfile" close={()=>setDel('')}><p>Delete the selected workspace file?</p><Button variant="danger" disabled={op.busy} onClick={async()=>{const r=await op.run(()=>cloud.deleteFile(del),'File deleted.');if(r!==undefined){if(selected?.file_id===del)setSelected(null);setDel('');}}}>Delete</Button></Modal>}</Page>}
export function ImagesPage(){const q=useData(['images'],cloud.images,2500);const op=useOperation();const [inspect,setInspect]=useState<ImageRecord|null>(null),[del,setDel]=useState<ImageRecord|null>(null);return <Page title="Images" description="Your authorized local image catalog. A passed scan is not a guarantee of safety." actions={<Button onClick={()=>navigate('/dockerhub')}>Search DockerHub</Button>}><Message error={op.error} notice={op.notice}/><Panel><QueryView query={q}>{d=><DataTable rows={d} rowKey={r=>r.image_id} searchText={r=>`${r.name}:${r.tag} ${r.digest} ${r.scan}`} columns={[{label:'Image',render:r=><b>{r.name}:{r.tag}</b>,sort:r=>r.name},{label:'Size',render:r=>`${r.size_mib} MiB`,sort:r=>r.size_mib},{label:'Scan',render:r=><Badge>{r.scan}</Badge>},{label:'Severity',render:r=>`${r.critical} critical / ${r.high} high`},{label:'Created',render:r=>date(r.created_at),sort:r=>r.created_at},{label:'Actions',render:r=><div className="actions wrap"><Button variant="secondary" onClick={()=>setInspect(r)}>Inspect</Button><Button disabled={r.scan!=='passed'} onClick={()=>navigate('/containers/create?image='+encodeURIComponent(`${r.name}:${r.tag}`))}>Launch</Button><Button variant="danger" onClick={()=>setDel(r)}>Delete</Button></div>}]}/>}</QueryView></Panel>{inspect&&<Modal title="Image metadata" close={()=>setInspect(null)}><div className="summary-rows"><div><span>Image</span><b>{inspect.name}:{inspect.tag}</b></div><div><span>Digest</span><b className="break">{inspect.digest}</b></div><div><span>Scan</span><Badge>{inspect.scan}</Badge></div><div><span>Scan date</span><b>{date(inspect.scan_at)}</b></div><div><span>Critical / high</span><b>{inspect.critical} / {inspect.high}</b></div></div></Modal>}{del&&<Modal title="Delete image" close={()=>setDel(null)}><Message error={op.error}/><p>Delete {del.name}:{del.tag}? The server will reject images still in use.</p><Button variant="danger" disabled={op.busy} onClick={async()=>{if(await op.run(()=>cloud.removeImage(del.image_id),'Delete job queued.'))setDel(null);}}>Delete image</Button></Modal>}</Page>}
export function RegistryPage(){
  const [text,setText]=useState('');
  const [results,setResults]=useState<RegistryResult[]|null>(null);
  const [searching,setSearching]=useState(false);
  const [searchError,setSearchError]=useState('');
  const [selected,setSelected]=useState<RegistryResult|null>(null);
  const [tag,setTag]=useState('');
  const [direct,setDirect]=useState(false);
  const [repo,setRepo]=useState('');
  const [directTag,setDirectTag]=useState('latest');
  const op=useOperation();
  async function search(){
    const query=text.trim();
    if(!query||searching)return;
    setSearching(true);setSearchError('');setResults(null);
    try{
      const rows=await cloud.registry(query);
      if(!Array.isArray(rows))throw Error('Registry returned an unexpected response.');
      setResults(rows);
    }catch(e){
      setSearchError(e instanceof Error?e.message:'Registry search failed.');
    }finally{setSearching(false);}
  }
  async function pull(name:string,version:string){
    if(await op.run(()=>cloud.pull(name.trim(),version.trim()),'Pull job accepted. Review the image scan after completion.')){
      setSelected(null);setDirect(false);
    }
  }
  return <Page title="DockerHub" description="Search DockerHub and pull images into your private rootless Podman catalog.">
    <Panel>
      <form className="actions wrap" onSubmit={e=>{e.preventDefault();void search();}}>
        <input aria-label="Search DockerHub" placeholder="Search images, e.g. alpine" value={text} disabled={searching} onChange={e=>setText(e.target.value)}/>
        <Button type="submit" disabled={searching||!text.trim()}>{searching?<Busy/>:<Search size={16}/>} {searching?'Searching registry…':'Search registry'}</Button>
        <Button type="button" variant="secondary" onClick={()=>{setDirect(true);op.clear();}}>Pull by name and tag</Button>
      </form>
    </Panel>
    <Message error={searchError||op.error} notice={op.notice}/>
    {searching&&<Panel><div className="actions"><Busy/> Fetching repositories and tags from DockerHub…</div></Panel>}
    {!searching&&results!==null&&<div className="os-grid">
      {results.map(r=><Panel key={r.name} title={r.name} subtitle={r.description}>
        <div className="actions wrap">{r.official&&<Badge tone="green">Official image</Badge>}{r.tags.map(t=><span className="tag" key={t}>{t}</span>)}</div>
        <Button className="mt" onClick={()=>{op.clear();setSelected(r);setTag(r.tags.includes('latest')?'latest':r.tags[0]||'latest');}}>Pull image</Button>
      </Panel>)}
      {results.length===0&&<Panel>No matching registry images. Try a different repository name.</Panel>}
    </div>}
    {!searching&&results===null&&!searchError&&<Panel>Enter an image name to search DockerHub, or pull a known repository directly.</Panel>}
    {selected&&<Modal title={`Pull ${selected.name}`} close={()=>setSelected(null)}>
      <Message error={op.error}/>
      {selected.tags.length?<Field label="Image tag"><select value={tag} onChange={e=>setTag(e.target.value)}>{selected.tags.map(t=><option key={t}>{t}</option>)}</select></Field>:<Field label="Image tag"><input value={tag} onChange={e=>setTag(e.target.value)}/></Field>}
      <Button disabled={op.busy||!tag.trim()} onClick={()=>void pull(selected.name,tag)}>{op.busy?<Busy/>:'Pull to local catalog'}</Button>
    </Modal>}
    {direct&&<Modal title="Pull a DockerHub image" close={()=>setDirect(false)}>
      <Message error={op.error}/>
      <Field label="Repository"><input placeholder="alpine or library/alpine" value={repo} onChange={e=>setRepo(e.target.value)}/></Field>
      <Field label="Image tag"><input placeholder="latest" value={directTag} onChange={e=>setDirectTag(e.target.value)}/></Field>
      <Button disabled={op.busy||!repo.trim()||!directTag.trim()} onClick={()=>void pull(repo,directTag)}>{op.busy?<Busy/>:'Pull to local catalog'}</Button>
    </Modal>}
  </Page>
}
