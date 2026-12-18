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
