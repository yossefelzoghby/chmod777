"""Private reset delivery boundary. Adapters resolve a previously verified destination by immutable ID.
No caller-supplied email address, no token logging, no public retrieval endpoint.
"""
from typing import Protocol
class PasswordResetDelivery(Protocol):
    def resolve_verified_destination(self,user_id: str,username: str) -> str | None: ...
    def deliver(self,user_id: str,verified_destination: str,token: str,expires_in_seconds: int) -> None: ...
    def deliver_verification(self,user_id: str,destination: str,token: str,expires_in_seconds: int) -> None: ...

class MockResetDelivery(dict):
    """Explicit test-only sink; synthetic username is not a real verified address."""
    def resolve_verified_destination(self,user_id,username): return username
    def deliver(self,user_id,verified_destination,token,expires_in_seconds):
        self[verified_destination]=token
    def deliver_verification(self,user_id,destination,token,expires_in_seconds):
        self[('verify',destination)]=token

class LocalSMTPDelivery:
    """Loopback-only SMTP; synthetic reserved example addresses, never real recipients."""
    def __init__(self,host='127.0.0.1',port=1025):
        if host not in {'127.0.0.1','::1'} or not 1<=port<=65535:
            raise RuntimeError('Development email must use a loopback SMTP test server')
        self.host=host;self.port=port

    @classmethod
    def from_env(cls):
        import os
        mode=os.getenv('DEV_EMAIL_MODE','local_smtp')
        if mode=='disabled':return None
        if mode!='local_smtp':raise RuntimeError('Invalid development email mode')
        return cls(os.getenv('DEV_SMTP_HOST','127.0.0.1'),int(os.getenv('DEV_SMTP_PORT','1025')))

    def resolve_verified_destination(self,user_id,username):
        return None

    @staticmethod
    def synthetic_address(address):
        # Reserved domains only, even if a user enables a local relay accidentally.
        return ('\r' not in address and '\n' not in address and '@' in address
                and address.rsplit('@',1)[1].lower() in {'example.com','example.org','example.net'})

    def _send(self,destination,token,expires,kind):
        import smtplib
        from email.message import EmailMessage
        if not self.synthetic_address(destination):raise RuntimeError('Synthetic recipient required')
        message=EmailMessage()
        message['From']='chmod777-test@example.com';message['To']=destination
        message['Subject']='chmod777 development '+kind
        message.set_content(f'Local synthetic {kind}\nToken: {token}\nExpires in {expires} seconds.\n')
        try:
            with smtplib.SMTP(self.host,self.port,timeout=5) as smtp:
                smtp.send_message(message)
        except (OSError,smtplib.SMTPException):
            # Never propagate an SMTP transcript; it can contain credentials or token values.
            raise RuntimeError('Local delivery failed') from None

    def deliver(self,user_id,verified_destination,token,expires_in_seconds):
        self._send(verified_destination,token,expires_in_seconds,'password reset')

    def deliver_verification(self,user_id,destination,token,expires_in_seconds):
        self._send(destination,token,expires_in_seconds,'email verification')
