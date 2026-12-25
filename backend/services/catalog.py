"""Provisional synthetic catalog. 13 required OS families/configurations; mock versions/IDs require Member 2 sign-off."""
from backend.database.models import OSTemplate
from sqlalchemy import select

def entry(id,family,version,ram,disk,methods=('ssh','vnc'),boot='uefi',tpm=False,vcpu=1):
    return dict(id=id,name=id,family=family,version=version,min_vcpu=vcpu,min_ram_mib=ram,min_disk_gib=disk,boot_mode=boot,tpm_required=tpm,access_methods=list(methods),mock=True)
CATALOG={x['id']:x for x in [
    entry('freebsd-14','bsd','14',1024,10),
    entry('arch-linux','linux','rolling',1024,10),
    entry('ubuntu-24.04','linux','24.04',1024,10),
    entry('linux-mint-22','linux','22',2048,20),
    entry('fedora-42','linux','42',2048,20),
    entry('debian-12','linux','12',512,8),
    entry('bedrock-linux','linux','0.7',1024,10),
    entry('centos-stream-9','linux','9',1024,10),
    entry('rocky-9','linux','9',1024,10),
    entry('windows-10','windows','10',2048,32,('vnc',),vcpu=2),
    entry('windows-11','windows','11',4096,64,('vnc',),tpm=True,vcpu=2),
    entry('windows-server-2022','windows','2022 Desktop Experience',2048,32,('vnc',),vcpu=2),
    entry('windows-server-2022-core','windows','2022 Core Installation',1024,32,('vnc',),vcpu=2)]}

def catalog(s):
    overrides={x.id:x.enabled for x in s.scalars(select(OSTemplate))}
    return [{**v,'available':overrides.get(k,True)} for k,v in CATALOG.items()]

def validate(s,config,require_enabled=True):
    template=CATALOG.get(config['os'])
    if not template: return False
    row=s.get(OSTemplate,config['os'])
    if require_enabled and row and not row.enabled: return False
    methods={'ssh','vnc'} if config.get('access_method')=='both' else {config.get('access_method','ssh')}
    return (methods <= set(template['access_methods']) and all(config[k]>=template['min_'+k] for k in ('vcpu','ram_mib','disk_gib')) and (not config.get('ssh_public_key') or 'ssh' in methods) and (config.get('guest_auth_method','provisioned_account')!='ssh_key' or bool(config.get('ssh_public_key'))))
