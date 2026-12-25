"""Windows development-only DPAPI storage for the container encryption key.

No raw key is printed, committed or passed as an argument. The DPAPI file is
bound to the current Windows account, not portable to another machine.
For Linux or an externally managed key, set CONTAINER_SECRET_KEY privately.
"""
import os
from pathlib import Path
import subprocess
import sys
from cryptography.fernet import Fernet
from backend.security.container_secrets import checked_key

def _powershell(command, value):
    result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],
                          input=value,text=True,capture_output=True,check=False)
    if result.returncode or not result.stdout.strip():
        raise RuntimeError('Windows DPAPI secret storage failed; use a private externally managed CONTAINER_SECRET_KEY')
    return result.stdout.strip()

def load_key():
    existing=os.getenv('CONTAINER_SECRET_KEY')
    if existing:
        return checked_key(existing)
    if os.name!='nt':
        raise RuntimeError('Set a stable CONTAINER_SECRET_KEY privately for non-Windows development')
    path=Path(os.environ['LOCALAPPDATA'])/'chmod777'/'container-secret.dpapi'
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():
        raw=Fernet.generate_key().decode()
        encrypted=_powershell("$ErrorActionPreference='Stop'; ConvertFrom-SecureString (ConvertTo-SecureString ([Console]::In.ReadToEnd()) -AsPlainText -Force)",raw)
        try:
            with path.open('x',encoding='ascii') as f: f.write(encrypted+'\n')
            print('Created Windows-user-bound container secret key outside repository.',flush=True)
        except FileExistsError:
            pass
    raw=_powershell("$ErrorActionPreference='Stop'; $s=ConvertTo-SecureString ([Console]::In.ReadToEnd().Trim()); ([System.Management.Automation.PSCredential]::new('local',$s)).GetNetworkCredential().Password",path.read_text(encoding='ascii'))
    return checked_key(raw)

def main():
    modes={'verify':['-m','backend.tests.review_postgres'],
           'api':['-m','uvicorn','backend.main:app_factory','--factory','--host','127.0.0.1','--port','8000'],
           'worker':['-m','backend.jobs.worker']}
    if len(sys.argv)!=2 or sys.argv[1] not in modes: raise SystemExit('Usage: python -m backend.security.local_dev_key verify|api|worker')
    if os.getenv('APP_MODE','development')!='development': raise SystemExit('Development-only launcher')
    env=os.environ.copy()
    if sys.argv[1]=='worker':
        env.pop('MFA_ENCRYPTION_KEY',None);env.pop('CONTAINER_SECRET_KEY',None)
    else: env['CONTAINER_SECRET_KEY']=load_key()
    raise SystemExit(subprocess.call([sys.executable,*modes[sys.argv[1]]],env=env))

if __name__=='__main__':main()
