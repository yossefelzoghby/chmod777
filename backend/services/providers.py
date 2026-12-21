"""Version 1 provider boundaries. Real adapters must be supplied by the team.
No shell, host address or host path is accepted from clients.
"""
from typing import Protocol
from dataclasses import dataclass
from sqlalchemy.orm import Session
from backend.database.models import Resource, MockRuntime, MockWallet, MockCredit, MockPricing, MockDebit, UsageEvent, User
from sqlalchemy import select, func
from backend.services.catalog import CATALOG
from backend.services.billing_quotes import INITIAL_CREDIT_MILLI, DEFAULT_BASE, plan, quote
from backend.schemas.resources import Estimate

@dataclass(frozen=True)
class Result:
    state: str
    engine_ref: str | None

@dataclass(frozen=True)
class OperationContext:
    job_id: str
    owner_id: str
    resource_id: str
    operation: str
    system_action: bool
    idempotency_key: str

class VirtualizationProvider(Protocol):
    def execute(self, s: Session, context: OperationContext, resource: Resource, payload: dict | None) -> Result: ...
    def confirms_absent(self,s: Session,resource: Resource) -> bool: ...
    def apply(self, s: Session, resource: Resource, operation: str) -> Result: ...
    def configure(self,s: Session,resource: Resource,config: dict) -> Result: ...
    def metrics(self,resource: Resource) -> dict: ...
class PodmanProvider(VirtualizationProvider, Protocol):
    def registry_search(self, query: str) -> dict: ...
    def registry_tags(self, reference: str) -> dict: ...
    def logs(self, resource: Resource) -> dict: ...
    def scan(self, resource: Resource) -> dict: ...
    def image_size_gib(self, config: dict) -> int: ...
    def metrics(self, resource: Resource) -> dict: ...
class HostCapacityProvider(Protocol):
    def capacity(self) -> dict: ...
class ProvisioningProvider(Protocol):
    def validate_template(self, template: str) -> bool: ...
class NetworkProvider(Protocol):
    def describe(self, s: Session, resource: Resource) -> dict: ...
class RemoteSessionProvider(Protocol):
    def authorize(self, resource: Resource, method: str) -> bool: ...
class BillingProvider(Protocol):
    def authorize(self, s: Session, owner: str, config: dict) -> bool: ...
    def view(self, s: Session, owner: str, view: str, offset:int=0, limit:int=25) -> dict: ...
    def admin_transactions(self,s: Session,offset: int,limit: int) -> dict: ...
    def estimate(self,s: Session,request: Estimate) -> dict: ...
    def credit(self,s: Session,owner: str,actor: str,amount: int,reason: str,request_id: str,idempotency_key: str) -> dict: ...
    def pricing(self,s: Session,resource_type: str,rate: int) -> dict: ...

TRANSITIONS = {'create':({'creating'},'stopped'), 'pull':({'creating'},'stopped'), 'build':({'creating'},'stopped'), 'start':({'stopped'},'running'), 'shutdown':({'running','paused'},'stopped'), 'force-stop':({'running','paused'},'stopped'), 'stop':({'running','paused'},'stopped'), 'restart':({'running'},'running'), 'pause':({'running'},'paused'), 'resume':({'paused'},'running'), 'delete':({'stopped','failed','creating'},'deleted')}

class MockCompute:
    def execute(self,s,context,resource,payload=None):
        if (context.owner_id,context.resource_id)!=(resource.owner_id,resource.id):
            raise ValueError('identity_mismatch')
        if context.operation=='configure':
            if not isinstance(payload,dict): raise ValueError('invalid_payload')
            return self.configure(s,resource,payload)
        if payload is not None: raise ValueError('unexpected_payload')
        return self.apply(s,resource,context.operation)
    def confirms_absent(self,s,resource):
        return s.get(MockRuntime,resource.id) is None
    def registry_search(self,query):
        return {'mock':True,'results':[x for x in ('docker.io/library/alpine:3.21','docker.io/library/nginx:1.27') if query.lower() in x]}
    def registry_tags(self,reference):
        return {'mock':True,'tags':{'docker.io/library/alpine':['3.21'],'docker.io/library/nginx':['1.27']}.get(reference,[])}
    def logs(self,resource):
        return {'mock':True,'lines':[]}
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

    def configure(self,s,resource,config):
        runtime=s.get(MockRuntime,resource.id)
        if resource.state!='stopped' or not runtime or runtime.state!='stopped': raise ValueError('invalid_runtime_state')
        return Result(runtime.state,runtime.engine_ref)
    def metrics(self,resource):
        running=resource.state=='running'
        return {'mock':True,'state':resource.state,'cpu_percent':12.5 if running else 0,'ram_used_mib':resource.config.get('ram_mib',0)//3 if running else 0,'disk_allocated_gib':resource.config.get('disk_gib',0),'network_rx_bytes':1024 if running else 0,'network_tx_bytes':512 if running else 0}
    def scan(self,resource): return {'mock':True,'status':'not_scanned','findings':[],'verdict':'unknown'}
    def image_size_gib(self,config): return 2
class MockHostCapacity:
    def capacity(self): return {'vms':32,'containers':64,'vcpu':64,'ram_mib':131072,'disk_gib':2000,'remote_sessions':128}
class MockProvisioning:
    def validate_template(self,template): return template in CATALOG
class MockNetwork:
    def describe(self,s,resource): return {'mock':True,'isolated':True,'addresses':[]}
class MockRemote:
    def authorize(self,resource,method): return resource.state=='running' and method in (({'ssh','vnc'} if resource.config.get('access_method')=='both' else {resource.config.get('access_method','ssh')}) if resource.kind=='vm' else {'terminal'})
class MockBilling:
    """Synthetic wallet/pricing fixtures only; no metering or charge engine."""
    def __init__(self, denied=()): self.denied=set(denied)
    def authorize(self,s,owner,config):
        wallet=s.get(MockWallet,owner)
        return owner not in self.denied and (wallet is None or wallet.balance_milli>0)
    def wallet(self,s,owner):
        row=s.get(MockWallet,owner)
        from decimal import Decimal
        balance=row.balance_milli if row else INITIAL_CREDIT_MILLI
        return {'mock':True,'balance_milli':balance,'initial_credit_milli':INITIAL_CREDIT_MILLI,'unit':'mCT','balance_ct':format(Decimal(balance)/1000,'f'),'initial_credit_ct':1000,'mct_per_ct':1000}
    def rate(self,s,kind):
        row=s.get(MockPricing,kind)
        return row.rate_milli if row else DEFAULT_BASE[kind]
    def pricing_plan(self,s,kind):
        row=s.get(MockPricing,kind)
        return plan(kind,row.rate_milli if row else DEFAULT_BASE[kind],row.version if row else 1)
    def view(self,s,owner,view,offset=0,limit=25):
        if view=='wallet': return self.wallet(s,owner)
        if view=='pricing': return {'mock':True,'unit':'mCT/hour','credit_unit':'mCT','mct_per_ct':1000,'plans':[self.pricing_plan(s,k) for k in ('vm','container','image')]}
        from backend.services.pagination import page, metadata
        if view=='transactions':
            from sqlalchemy import union_all, literal
            combined=union_all(
                select(MockCredit.id,MockCredit.amount_milli.label('amount_milli'),MockCredit.created_at,literal('credit').label('kind')).where(MockCredit.owner_id==owner),
                select(MockDebit.id,(-MockDebit.amount_milli).label('amount_milli'),MockDebit.created_at,literal('debit').label('kind')).where(MockDebit.owner_id==owner)
            ).subquery()
            rows=list(s.execute(select(combined).order_by(combined.c.created_at.desc(),combined.c.id.desc(),combined.c.kind.desc()).offset(offset).limit(limit+1)).mappings())
            return {'mock':True,'records':[dict(x) for x in rows[:limit]],'initial_credit_milli':INITIAL_CREDIT_MILLI,'pagination':metadata(offset,limit,len(rows)>limit)}
        if view=='usage':
            from backend.events.contract import serialize_usage
            rows,info=page(s,select(UsageEvent).where(UsageEvent.owner_id==owner).order_by(UsageEvent.occurred_at.desc(),UsageEvent.id.desc()),(offset,limit))
            return {'mock':True,'records':[serialize_usage(x) for x in rows],'pagination':info}
        spent=s.scalar(select(func.coalesce(func.sum(MockDebit.amount_milli),0)).where(MockDebit.owner_id==owner))
        credits=s.scalar(select(func.coalesce(func.sum(MockCredit.amount_milli),0)).where(MockCredit.owner_id==owner))
        from backend.services.control import usage
        return {**self.wallet(s,owner),'spending_milli':spent,'additional_credits_milli':credits,'allocated':usage(s,owner),'metering_available':False,'spending_scope':'externally posted synthetic debit fixtures only; no charge computation'}
    def admin_transactions(self,s,offset,limit):
        from sqlalchemy import union_all, literal
        combined=union_all(select(MockCredit.id,MockCredit.owner_id,MockCredit.amount_milli.label('amount_milli'),MockCredit.created_at,literal('credit').label('kind')),select(MockDebit.id,MockDebit.owner_id,(-MockDebit.amount_milli).label('amount_milli'),MockDebit.created_at,literal('debit').label('kind'))).subquery()
        from backend.services.pagination import metadata
        rows=list(s.execute(select(combined).order_by(combined.c.created_at.desc(),combined.c.id.desc(),combined.c.kind.desc()).offset(offset).limit(limit+1)).mappings())
        return {'records':[dict(row) for row in rows[:limit]],**metadata(offset,limit,len(rows)>limit)}
    def estimate(self,s,request):
        kind=request.resource_type
        row=s.get(MockPricing,kind)
        base,version=(row.rate_milli,row.version) if row else (DEFAULT_BASE[kind],1)
        if request.pricing_version and request.pricing_version!=plan(kind,base,version)['pricing_version']:
            raise ValueError('pricing_version_changed')
        return quote(kind,base,version,request.seconds(),request.state,request.allocation.model_dump() if request.allocation else None)
    def credit(self,s,owner,actor,amount,reason,request_id,idempotency_key):
        previous=s.scalar(select(MockCredit).where(MockCredit.actor_id==actor,MockCredit.idempotency_key==idempotency_key))
        if previous:
            if (previous.owner_id,previous.amount_milli,previous.reason)!=(owner,amount,reason): raise ValueError('idempotency_conflict')
            return {**self.wallet(s,owner),'replayed':True}
        row=s.get(MockWallet,owner)
        if row is None: row=MockWallet(owner_id=owner,balance_milli=INITIAL_CREDIT_MILLI);s.add(row)
        row.balance_milli+=amount
        s.add(MockCredit(owner_id=owner,actor_id=actor,amount_milli=amount,reason=reason,request_id=request_id,idempotency_key=idempotency_key))
        return {**self.wallet(s,owner),'replayed':False}
    def pricing(self,s,resource_type,rate):
        from backend.services.control import capacity_lock
        capacity_lock(s)
        row=s.get(MockPricing,resource_type)
        if row:
            row.rate_milli=rate
            row.version+=1
        else:
            row=MockPricing(id=resource_type,rate_milli=rate,version=2);s.add(row)
        s.flush()
        return {'mock':True,**plan(resource_type,rate,row.version)}

@dataclass
class Providers:
    virtualization: VirtualizationProvider
    provisioning: ProvisioningProvider
    network: NetworkProvider
    remote: RemoteSessionProvider
    podman: PodmanProvider
    billing: BillingProvider
    host: HostCapacityProvider

def mock_providers(): return Providers(MockCompute(),MockProvisioning(),MockNetwork(),MockRemote(),MockCompute(),MockBilling(),MockHostCapacity())
