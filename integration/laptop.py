"""Local inventory only. Never approve templates or expose paths over HTTP."""
import json, os, shutil, subprocess, hashlib, sys
from pathlib import Path
from provisioning.catalog_manager import list_templates
from billing.pricing import make_v1_policy, ResourceAllocation

ROOT=Path(__file__).resolve().parents[1]
IDS=dict(zip('freebsd arch-linux ubuntu linux-mint fedora debian bedrock-linux centos-stream rocky-linux windows-11'.split(),
             'freebsd arch ubuntu mint fedora debian bedrock centos rocky win11'.split()))
ALIASES={'ubuntu':['ubuntu-desktop-master.qcow2'],'freebsd':['freebsd-v2.qcow2'],
         'windows-11':['windows11.qcow2','win11.qcow2','windows-11-master.qcow2','windows11-master.qcow2','win11-master.qcow2'],
         'bedrock-linux':['bedrock.qcow2','bedrock-master.qcow2','bedrock-linux-master.qcow2']}
def probe(*args):
    try:
        return subprocess.check_output(args,timeout=12,stderr=subprocess.DEVNULL,text=True).strip()
    except (OSError,subprocess.SubprocessError):
        return None

def candidates():
    # Bounded discovery on Windows, WSL home and known Linux image stores.
    roots=[Path('/mnt/e'),Path.home(),Path('/var/lib/libvirt/images'),Path('/srv'),Path('/opt/chmod777')]
    if os.getenv('CHMOD_IMAGE_ROOT'):
        roots.insert(0,Path(os.environ['CHMOD_IMAGE_ROOT']))
    for root in roots:
        if not root.is_dir(): continue
        for base,dirs,files in os.walk(root):
            p=Path(base)
            if len(p.relative_to(root).parts)>=7: dirs.clear()
            dirs[:]=[d for d in dirs if not d.startswith(('.','$')) and d.lower() not in
                     {'node_modules','windows','program files','system volume information','venv','__pycache__','program files (x86)'}]
            for name in files:
                if name.lower().endswith('.qcow2') and not (p/name).is_symlink():
                    yield p/name

def inspect_image(path,expected):
    if not path.is_file() or not os.access(path,os.R_OK): return 'Unreadable'
    if not expected or len(expected)!=64: return 'No trusted digest'
    with path.open('rb') as f:
        digest=hashlib.file_digest(f,'sha256').hexdigest()
    if digest!=expected: return 'Checksum mismatch'
    raw=probe('qemu-img','info','-f','qcow2','--output=json',str(path))
    if not raw: return 'QCOW2 inspection unavailable'
    info=json.loads(raw)
    if info.get('format')!='qcow2' or info.get('backing-filename') or info.get('encrypted') or info.get('format-specific',{}).get('data',{}).get('data-file'):
        return 'Unsupported master'
    return 'Verified local file'

def scan():
    print('Looking for QCOW2 masters on E: and in WSL. Reading checksums can take several minutes.',flush=True)
    paths=list(candidates())
    rows=[]
    for t in list_templates():
        k=t['os_id']
        if k not in IDS: continue
        names=[t['template_reference'].lower(),*ALIASES.get(k,[])]
        found=[p for p in paths if p.name.lower() in names]
        status='Not located'
        for p in found:
            print(k,p,flush=True)
            try: status=inspect_image(p,t.get('template_sha256'))
            except (ValueError,OSError): status='Inspection failed'
            if status=='Verified local file': break
        print(k,status,flush=True)
        a=t.get('minimum_resources',t['resources'])
        cost=make_v1_policy().hourly_rate_ct('vm',ResourceAllocation(**dict(cpu=a['vcpu'],ram_mib=a['ram_mib'],disk_gib=a['disk_gib'])),'running')
        rows.append(dict(id=IDS[k],sourceId=k,status=status,version=t.get('verified_version') or t['version'],
                         min_cpu=a['vcpu'],min_ram_mib=a['ram_mib'],min_disk_gib=a['disk_gib'],
                         ssh=t['ssh'],vnc=t['vnc'],hourly=str(cost)))
    rootless=probe('podman','--remote=false','info','--format','{{.Host.Security.Rootless}}')=='true'
    images=probe('podman','--remote=false','images','-q') if rootless else None
    host=dict(kvm=os.access('/dev/kvm',os.R_OK|os.W_OK),libvirt=probe('virsh','-r','-c','qemu:///system','list','--all') is not None,
              podman=rootless,imageCount=len(set(images.splitlines())) if images is not None else None,
              freeGiB=shutil.disk_usage('/mnt/e').free//2**30 if Path('/mnt/e').exists() else None)
    print('HOST',host)
    print('Verified',sum(r['status']=='Verified local file' for r in rows),'of',len(rows))
    return {'templates':rows,'host':host}
if __name__=='__main__':
    report=scan()
    (ROOT/'frontend/src/laptop.json').write_text(json.dumps(report,indent=2))
    (ROOT/'Laptop-status.txt').write_text('\n'.join(
        [r['sourceId']+' - '+r['status'] for r in report['templates']]+[str(report['host'])]))
