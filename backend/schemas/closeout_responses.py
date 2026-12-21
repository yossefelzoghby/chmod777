"""Explicit successful response types. Runtime FastAPI serialization enforces the same contract."""
from typing import Generic, TypeVar, Literal, Annotated
from pydantic import BaseModel, Field
from backend.schemas.final_responses import AccountData, AccountResponse, WalletData, WalletResponse, PlansData, PlansResponse, EstimateResponse, PlanData
from backend.schemas.resources import Port, Volume

T=TypeVar('T')
class Envelope(BaseModel,Generic[T]):
    data:T
    request_id:str
class PageMetadata(BaseModel):
    offset:int
    limit:int
    has_more:bool
    next_offset:int|None
class Page(Envelope[T],Generic[T]):
    pagination:PageMetadata

State=Literal['creating','stopped','running','paused','failed','deleting','deleted']
Kind=Literal['vm','container','image','dockerfile']
JobState=Literal['pending','running','succeeded','failed','cancelled']

class QuotaData(BaseModel):
    vms:int
    containers:int
    vcpu:int|float
    ram_mib:int
    disk_gib:int
    remote_sessions:int
class ResourceSummary(BaseModel):
    id:str
    kind:Kind
    name:str
    state:State
class AdminResource(ResourceSummary):
    owner_id:str
class UserResource(ResourceSummary):
    created_at:str
class PublicVMConfig(BaseModel):
    os:str
    vcpu:int
    ram_mib:int
    disk_gib:int
    hostname:str
    access_method:Literal['ssh','vnc','both']
    username:str|None=None
    guest_auth_method:Literal['provisioned_account','ssh_key']|None=None
class PublicContainerConfig(BaseModel):
    image_id:str
    cpu_limit:float
    ram_mib:int
    disk_gib:int
    command:list[str]=Field(default_factory=list)
    ports:list[Port]=Field(default_factory=list)
    volumes:list[Volume]=Field(default_factory=list)
    restart_policy:Literal['no','on-failure','unless-stopped']='no'
    network_id:str|None=None
class PublicImageConfig(BaseModel):
    reference:str|None=None
    dockerfile_id:str|None=None
    format:Literal['Dockerfile','Containerfile']|None=None
    disk_gib:int|None=None
    name:str|None=None
class PublicDockerfileConfig(BaseModel):
    content:str
    format:Literal['Dockerfile','Containerfile']|None=None
class PublicResourceBase(AdminResource):
    created_at:str
    mock:Literal[True]
class PublicVM(PublicResourceBase):
    kind:Literal['vm']
    config:PublicVMConfig
class PublicContainer(PublicResourceBase):
    kind:Literal['container']
    config:PublicContainerConfig
class PublicImage(PublicResourceBase):
    kind:Literal['image']
    config:PublicImageConfig
class PublicDockerfile(PublicResourceBase):
    kind:Literal['dockerfile']
    config:PublicDockerfileConfig
ResourceData=Annotated[PublicVM|PublicContainer|PublicImage|PublicDockerfile,Field(discriminator='kind')]
class ResourceResponse(Envelope[ResourceData]):pass
class JobData(BaseModel):
    id:str
    job_id:str
    resource_id:str|None
    operation:str
    state:JobState
    error:str|None
    created_at:str
    finished_at:str|None
class JobResponse(Envelope[JobData]):pass
class JobEventData(BaseModel):
    state:JobState
    timestamp:str
class JobDetail(JobData):
    events:list[JobEventData]
class TemplateData(BaseModel):
    id:str
    name:str
    family:str
    version:str
    min_vcpu:int
    min_ram_mib:int
    min_disk_gib:int
    boot_mode:str
    tpm_required:bool
    access_methods:list[Literal['ssh','vnc']]
    mock:Literal[True]
    available:bool
class MetricsData(BaseModel):
    id:str
    mock:Literal[True]
    state:State
    cpu_percent:float
    ram_used_mib:int
    disk_allocated_gib:int
    network_rx_bytes:int
    network_tx_bytes:int
class NetworkDescription(BaseModel):
    mock:Literal[True]
    isolated:bool
    addresses:list[str]
class NetworkCreated(BaseModel):
    id:str
    name:str
    mock:Literal[True]
class NetworkData(NetworkCreated):
    enabled:bool
class UsageShort(BaseModel):
    event_id:str
    event_type:str
    occurred_at:str
class Reconciliation(BaseModel):
    job_id:str
    source_sequence:int|None
    legacy_order_unknown:bool
class UsageAllocation(BaseModel):
    vcpu:int|None=None
    cpu_limit:float|None=None
    ram_mib:int|None=None
    disk_gib:int|None=None
class UsageData(UsageShort):
    schema_version:Literal['1.0']
    owner_id:str
    resource_id:str
    resource_type:Kind
    state_before:State
    state_after:State
    allocation:UsageAllocation
    reconciliation:Reconciliation
class RemoteTicket(BaseModel):
    id:str
    ticket:str
    expires_at:str
    mock:Literal[True]
    gateway_available:bool
class RemoteData(BaseModel):
    id:str
    resource_id:str
    method:Literal['ssh','vnc','terminal']
    expires_at:str
    revoked_at:str|None
    consumed_at:str|None
    started_at:str|None
    last_activity:str|None
    ended_at:str|None
    duration_seconds:int
    disconnect_reason:str|None
    mock:Literal[True]
class RemoteRevoked(RemoteData):
    revoked:bool
class NotificationData(BaseModel):
    id:str
    code:str
    job_id:str|None
    acknowledged:bool
    created_at:str
class ActivityData(BaseModel):
    id:str
    state:JobState
    operation:str
    created_at:str
class SecurityData(BaseModel):
    request_id:str
    code:str
    actor_id:str|None
    timestamp:str
class AuditData(BaseModel):
    actor_id:str
    target_id:str
    action:str
    reason:str
    timestamp:str
    request_id:str
    result:Literal['succeeded','failed']
class UserMetrics(BaseModel):
    mock:Literal[True]
    allocated:QuotaData
    quota:QuotaData
class Infrastructure(BaseModel):
    mock:Literal[True]
    capacity:QuotaData
    allocated:QuotaData
class AdminUser(AccountData):
    allocated:QuotaData
    quota:QuotaData|None
    dashboard_session_seconds:int
    dashboard_duration_definition:str
    dashboard_duration_billed:bool
    wallet:WalletData|None
class SessionDuration(BaseModel):
    seconds:int
    definition:str
    billed:bool
class TransactionData(BaseModel):
    id:str
    amount_milli:int
    kind:Literal['credit','debit']
    created_at:int
class AdminTransaction(TransactionData):
    owner_id:str
class Transactions(BaseModel):
    mock:Literal[True]
    records:list[TransactionData]
    initial_credit_milli:int
class UsageHistory(BaseModel):
    mock:Literal[True]
    records:list[UsageData]
class TransactionsNested(Transactions):
    pagination:PageMetadata
class UsageNested(UsageHistory):
    pagination:PageMetadata
class BillingSummary(WalletData):
    spending_milli:int
    additional_credits_milli:int
    allocated:QuotaData
    metering_available:bool
    spending_scope:str
class AdminWallet(BaseModel):
    wallet:WalletData
    summary:BillingSummary
    transactions:TransactionsNested
    usage:UsageNested
class AdminTransactions(PageMetadata):
    records:list[AdminTransaction]
class AdminBilling(BaseModel):
    mock:Literal[True]
    pricing:PlansData
    transactions:AdminTransactions
    transaction_scope:str
class CreditResult(WalletData):
    replayed:bool
class PricingResult(PlanData):
    mock:Literal[True]
class ResourceRemaining(BaseModel):
    id:str
    kind:Kind
    state:State
class CleanupStatus(BaseModel):
    mock:Literal[True]
    status:Literal['in_progress','complete','requires_attention','pending']
    jobs:list[JobData]
    remaining_resources:list[ResourceRemaining]
    allocated:QuotaData
    physical_cleanup_available:bool
class CleanupResult(BaseModel):
    mock:Literal[True]
    job_ids:list[str]
    phase:Literal['compute','images']
    retains_user_files_and_history:bool
    physical_cleanup_available:bool
class DeletePreview(BaseModel):
    user_id:str
    status:Literal['active','inactive','deleted']
    allocated:QuotaData
    preserves_files_and_history:bool
    permanent_cleanup_available:bool
    mock_cleanup_available:bool
class SearchImages(BaseModel):
    mock:Literal[True]
    results:list[PublicImage]
class RegistryResults(BaseModel):
    mock:Literal[True]
    results:list[str]
class RegistryTags(BaseModel):
    mock:Literal[True]
    tags:list[str]
class ScanFinding(BaseModel):
    id:str
    severity:str
class ImageScan(BaseModel):
    mock:Literal[True]
    status:str
    findings:list[ScanFinding]
    verdict:str
class Logs(BaseModel):
    mock:Literal[True]
    lines:list[str]
class MFASecret(BaseModel):
    secret:str
    algorithm:Literal['SHA1']
    digits:int
    period_seconds:int
    expires_in_seconds:int
class MFAConfirmed(BaseModel):
    mfa_enrolled:bool
    reauthentication_required:bool
class Accepted(BaseModel):accepted:bool
class VerificationAccepted(Accepted):already_verified:bool
class LoggedOut(BaseModel):logged_out:bool
class PasswordChanged(BaseModel):password_changed:bool
class Heartbeat(BaseModel):last_activity:str
class Deleted(BaseModel):deleted:bool
class Shared(BaseModel):shared:bool
class Acknowledged(BaseModel):acknowledged:bool
class Anonymized(BaseModel):
    user_id:str
    anonymized_at:str
    replayed:bool
    history_preserved:bool
class Health(BaseModel):
    mock:Literal[True]
    database:Literal['healthy','unavailable']
    worker:Literal['healthy','stale','unseen']
    worker_last_seen:int|None
    heartbeat_timeout_seconds:int

def models_for_route(name,path):
    # Explicit model for every operation, including dynamically registered resource actions.
    result={
        'register':AccountResponse,'login':AccountResponse,'me':AccountResponse,'profile':AccountResponse,
        'confirm_email':AccountResponse,'create_user':AccountResponse,'list_users':Envelope[list[AccountData]],
        'get_user':Envelope[AdminUser],'user_resources':Envelope[list[UserResource]],
        'logout':Envelope[LoggedOut],'password':Envelope[PasswordChanged],'reset_confirm':Envelope[PasswordChanged],
        'reset_request':Envelope[Accepted],'admin_reset':Envelope[Accepted],'email_verification':Envelope[VerificationAccepted],
        'start_mfa':Envelope[MFASecret],'confirm_mfa':Envelope[MFAConfirmed],'duration':Envelope[SessionDuration],
        'audit':Envelope[list[AuditData]],'patch_quota':Envelope[QuotaData],
        'cleanup':Envelope[CleanupResult],'preview':Envelope[DeletePreview],'anonymize':Envelope[Anonymized],'health':Envelope[Health],
        'templates':Envelope[list[TemplateData]],'template':Envelope[TemplateData],'toggle_template':Envelope[TemplateData],
        'create_vm':JobResponse,'create_container':JobResponse,'pull':JobResponse,'build':JobResponse,
        'create_dockerfile':ResourceResponse,'edit_dockerfile':ResourceResponse,'delete_dockerfile':Envelope[Deleted],
        'search_local':Envelope[SearchImages],'share_image':Envelope[Shared],'unshare_image':Envelope[Shared],
        'image_scan':Envelope[ImageScan],'create_network':Envelope[NetworkCreated],'networks':Envelope[list[NetworkData]],
        'search_registry':Envelope[RegistryResults],'registry_tags':Envelope[RegistryTags],
        'rename_vm':ResourceResponse|JobResponse,'configure_vm':JobResponse,'expand_disk':JobResponse,
        'vm_network':Envelope[NetworkDescription],'vm_usage':Page[list[UsageShort]],'logs':Envelope[Logs],
        'consume':Envelope[RemoteData],'sessions':Page[list[RemoteData]],'revoke_session':Envelope[RemoteRevoked],
        'jobs':Envelope[list[JobData]],'job':Envelope[JobDetail],'cancel':JobResponse,
        'notifications':Page[list[NotificationData]],'acknowledge':Envelope[Acknowledged],'metrics':Envelope[UserMetrics],
        'activity':Page[list[ActivityData]],'billing_wallet':WalletResponse,'billing_pricing':PlansResponse,
        'billing_usage':Page[UsageHistory],'billing_transactions':Page[Transactions],'billing_summary':Envelope[BillingSummary],
        'resources':Envelope[list[AdminResource]],'security':Page[list[SecurityData]],'estimate':EstimateResponse,
        'admin_wallet':Envelope[AdminWallet],'admin_credit':Envelope[CreditResult],'admin_billing':Envelope[AdminBilling],
        'admin_pricing':Envelope[PricingResult],'admin_pricing_plan':Envelope[PricingResult],
        'infrastructure':Envelope[Infrastructure],'cleanup_status':Envelope[CleanupStatus],
    }.get(name)
    if name=='heartbeat':return Envelope[RemoteData] if '/sessions/' in path else Envelope[Heartbeat]
    if result:return result
    if name in {'admin_activate','admin_deactivate','admin_force-logout','admin_soft-delete','admin_delete'}:return AccountResponse
    if name in {'ssh_session','vnc_session','terminal_session'}:return Envelope[RemoteTicket]
    if name.rsplit('_',1)[0] in {'vm','container','image','dockerfile'}:
        suffix=name.rsplit('_',1)[1]
        if suffix=='list':return Envelope[list[ResourceData]]
        if suffix=='detail':return ResourceResponse
        if suffix=='metrics':return Envelope[MetricsData]
        return JobResponse
    raise RuntimeError('No explicit response model for '+name+' '+path)
