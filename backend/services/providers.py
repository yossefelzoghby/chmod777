"""Version 1 provider boundaries. Real adapters must be supplied by the team.
No shell, host address or host path is accepted from clients.
"""
from typing import Protocol
from dataclasses import dataclass
from sqlalchemy.orm import Session
from backend.database.models import Resource, MockRuntime

@dataclass(frozen=True)
class Result:
    state: str
    engine_ref: str | None

class VirtualizationProvider(Protocol):
    def apply(self, s: Session, resource: Resource, operation: str) -> Result: ...
class PodmanProvider(VirtualizationProvider, Protocol): ...
class ProvisioningProvider(Protocol):
    def validate_template(self, template: str) -> bool: ...
class NetworkProvider(Protocol):
    def describe(self, s: Session, resource: Resource) -> dict: ...
class RemoteSessionProvider(Protocol):
    def authorize(self, resource: Resource, method: str) -> bool: ...
class BillingProvider(Protocol):
    def authorize(self, s: Session, owner: str, config: dict) -> bool: ...
    def view(self, s: Session, owner: str, view: str) -> dict: ...

TRANSITIONS = {'create':({'creating'},'stopped'), 'pull':({'creating'},'stopped'), 'build':({'creating'},'stopped'), 'start':({'stopped'},'running'), 'shutdown':({'running','paused'},'stopped'), 'force-stop':({'running','paused'},'stopped'), 'stop':({'running','paused'},'stopped'), 'restart':({'running'},'running'), 'pause':({'running'},'paused'), 'resume':({'paused'},'running'), 'delete':({'stopped','failed','creating'},'deleted')}

class MockCompute:
    def apply(self,s,resource,operation):
        states, target=TRANSITIONS[operation]
        runtime=s.get(MockRuntime,resource.id)
        actual=runtime.state if runtime else resource.state
        if actual not in states: raise ValueError('invalid_runtime_state')
        if runtime is None:
            runtime=MockRuntime(resource_id=resource.id,state=target,engine_ref='mock-'+resource.id)
            s.add(runtime)
        else: runtime.state=target
        s.flush()
        return Result(runtime.state,runtime.engine_ref)

class MockProvisioning:
    def validate_template(self,template): return template in {'ubuntu-24.04','debian-12'}
class MockNetwork:
    def describe(self,s,resource): return {'mock':True,'isolated':True,'addresses':[]}
class MockRemote:
    def authorize(self,resource,method): return resource.state=='running' and method in ({'ssh','vnc'} if resource.kind=='vm' else {'terminal'})
class MockBilling:
    """Synthetic contract stub only, no rates, wallet mutations or charge logic."""
    def __init__(self, denied=()): self.denied=set(denied)
    def authorize(self,s,owner,config): return owner not in self.denied
    def view(self,s,owner,view): return {'mock':True,'available':owner not in self.denied,'view':view,'records':[]}

@dataclass
class Providers:
    virtualization: VirtualizationProvider
    provisioning: ProvisioningProvider
    network: NetworkProvider
    remote: RemoteSessionProvider
    podman: PodmanProvider
    billing: BillingProvider

def mock_providers(): return Providers(MockCompute(),MockProvisioning(),MockNetwork(),MockRemote(),MockCompute(),MockBilling())
