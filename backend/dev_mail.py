"""Private loopback-only SMTP test mailbox. Synthetic messages are held in memory.
Use from a private local terminal, not CI; do not share message bodies or tokens.
"""
import logging
import os
from collections import deque
from threading import Lock
from email import policy
from email.parser import BytesParser
from backend.services.reset_delivery import LocalSMTPDelivery

class Inbox:
    def __init__(self):
        self.messages=deque(maxlen=100)
        self.lock=Lock()
        self.fail=False
    async def handle_DATA(self,server,session,envelope):
        if self.fail:return '451 Synthetic delivery unavailable'
        if not all(LocalSMTPDelivery.synthetic_address(x) for x in envelope.rcpt_tos):
            return '550 Synthetic recipients only'
        msg=BytesParser(policy=policy.default).parsebytes(envelope.original_content)
        with self.lock: self.messages.append(msg)
        return '250 Accepted'
    def snapshot(self):
        with self.lock:return list(self.messages)

def server(inbox,port):
    from aiosmtpd.controller import Controller
    # Disable SMTP protocol debug output entirely (it may include message bodies).
    logging.getLogger('mail.log').setLevel(logging.CRITICAL)
    return Controller(inbox,hostname='127.0.0.1',port=port,data_size_limit=16384)

def main():
    if os.getenv('APP_MODE','development')!='development':
        raise SystemExit('Development only')
    port=int(os.getenv('DEV_SMTP_PORT','1025'))
    inbox=Inbox();smtp=server(inbox,port);smtp.start()
    try:
        print('Local synthetic mailbox, localhost only. Commands: list, read INDEX, clear, quit.')
        while True:
            cmd=input('mail> ').strip().split()
            if cmd==['quit']:break
            if cmd==['list']:
                for i,m in enumerate(inbox.snapshot()):print(i,m['To'],m['Subject'])
            elif len(cmd)==2 and cmd[0]=='read' and cmd[1].isdigit():
                msgs=inbox.snapshot();i=int(cmd[1])
                if i<len(msgs):print(msgs[i].get_body(preferencelist=('plain',)).get_content())
            elif cmd==['clear']:
                with inbox.lock:inbox.messages.clear()
    except (KeyboardInterrupt,EOFError):pass
    finally:smtp.stop()

if __name__=='__main__':main()
