"""Local mock CLI: issue a ticket, upgrade, exchange bytes and resize. No shell."""
import json, urllib.request, getpass
from websockets.sync.client import connect
from .app import VA

def main():
    token=getpass.getpass('Temporary mock bearer: ')
    headers={'Origin':'http://127.0.0.1:8765','Authorization':'Bearer '+token,'Content-Type':'application/json'}
    base='http://127.0.0.1:8765/api/v1/console/'
    for method in ('ssh','vnc'):
        req=urllib.request.Request(base+'sessions',data=json.dumps({'vm_id':VA,'method':method}).encode(),headers=headers)
        with urllib.request.urlopen(req,timeout=5) as r: ticket=json.load(r)
        with connect(base.replace('http:','ws:')+'connect/'+method+'/'+ticket['session_id'],origin=headers['Origin'],additional_headers={'Authorization':headers['Authorization']},subprotocols=['binary','ticket.'+ticket['ticket']],open_timeout=5) as ws:
            if method=='ssh': ws.send(json.dumps({'cols':100,'rows':40}))
            payload=b'mock echo only'; ws.send(payload)
            assert ws.recv(timeout=5)==payload
            print(method.upper(), 'mock transport PASS')
    print('No actual VM or guest console was contacted.')
if __name__=='__main__': main()
