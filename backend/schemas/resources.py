from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator, EmailStr
from typing import Literal
from uuid import UUID

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')

class VMCreate(Strict):
    name: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+$')
    os: str = Field(min_length=1,max_length=100,pattern=r'^[a-z0-9.-]+$')
    vcpu: int = Field(ge=1,le=32,strict=True)
    ram_mib: int = Field(ge=256,le=65536,strict=True)
    disk_gib: int = Field(ge=1,le=1000,strict=True)
    hostname: str = Field(min_length=1,max_length=63,pattern=r'^[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?$')
    access_method: Literal['ssh','vnc','both'] = 'ssh'
    username: str = Field(default='clouduser',min_length=1,max_length=32,pattern=r'^[a-z_][a-z0-9_-]*$')
    guest_auth_method: Literal['provisioned_account','ssh_key']='provisioned_account'
    # Only public SSH keys. No plaintext guest passwords or arbitrary commands.
    ssh_public_key: str | None = Field(default=None,max_length=4096,pattern=r'^ssh-(ed25519|rsa) [A-Za-z0-9+/=]+(?: [^\r\n]*)?$')

class Port(Strict):
    requested_host_port: int | None = Field(default=None,ge=1024,le=65535,strict=True)
    container_port: int = Field(ge=1,le=65535,strict=True)
    protocol: Literal['tcp','udp']='tcp'

class Volume(Strict):
    name: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+$')
    target: str = Field(max_length=255,pattern=r'^/(data|app/data|mnt/data)(/[a-zA-Z0-9_-]+)*$')
    size_gib: int = Field(ge=1,le=1000,strict=True)

class ContainerCreate(Strict):
    name: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+$')
    image_id: UUID
    cpu_limit: float = Field(gt=0,le=32,allow_inf_nan=False,strict=True)
    ram_mib: int = Field(ge=64,le=65536,strict=True)
    disk_gib: int = Field(ge=1,le=1000,strict=True)

    command: list[str] = Field(default_factory=list,max_length=32)
    environment: dict[str,str] = Field(default_factory=dict,max_length=64,repr=False,json_schema_extra={"writeOnly":True,"description":"Protected environment values; never returned by the API. Use synthetic values during development."})
    ports: list[Port] = Field(default_factory=list,max_length=32)
    volumes: list[Volume] = Field(default_factory=list,max_length=16)
    restart_policy: Literal['no','on-failure','unless-stopped']='no'
    network_id: UUID | None = None

    @model_validator(mode='after')
    def validate_config(self):
        import re
        if any(not x or len(x)>1024 or '\x00' in x for x in self.command): raise ValueError('invalid command')
        if any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,127}',k) or len(v)>2048 or '\x00' in v for k,v in self.environment.items()): raise ValueError('invalid environment')
        mapped=[(p.requested_host_port,p.protocol) for p in self.ports if p.requested_host_port is not None]
        if len(set(mapped))!=len(mapped): raise ValueError('duplicate host port request')
        if len({(p.container_port,p.protocol) for p in self.ports})!=len(self.ports): raise ValueError('duplicate port')
        if len({v.name for v in self.volumes})!=len(self.volumes) or len({v.target for v in self.volumes})!=len(self.volumes): raise ValueError('duplicate volume')
        return self

class DockerfileCreate(Strict):
    format: Literal['Dockerfile','Containerfile']='Dockerfile'
    name: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*$')
    content: str = Field(min_length=1,max_length=65536)

    @model_validator(mode='after')
    def validate_workspace_path(self):
        parts = self.name.split('/')
        if any(part in ('.', '..') for part in parts):
            raise ValueError('invalid workspace path')
        if len(parts) > 1 and parts[-1] != self.format:
            raise ValueError('Dockerfile path must match its format')
        return self


class PullImage(Strict):
    reference: str = Field(min_length=1,max_length=200,pattern=r'^docker\.io/[a-z0-9][a-z0-9_.-]*/[a-z0-9][a-z0-9_.-]*:[a-zA-Z0-9_.-]+$')

class BuildImage(Strict):
    dockerfile_id: UUID
    name: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+$')

class Rename(Strict):
    name: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+$')

class QuotaPatch(Strict):
    vms: int | None = Field(default=None,ge=0,le=1000,strict=True)
    containers: int | None = Field(default=None,ge=0,le=1000,strict=True)
    vcpu: int | None = Field(default=None,ge=0,le=1000,strict=True)
    ram_mib: int | None = Field(default=None,ge=0,le=1048576,strict=True)
    disk_gib: int | None = Field(default=None,ge=0,le=100000,strict=True)
    remote_sessions: int | None = Field(default=None,ge=0,le=1000,strict=True)
    reason: str = Field(min_length=3,max_length=500)
    password: str = Field(min_length=12,max_length=128)
    otp: str = Field(pattern=r'^\d{6}$')

class ResetRequest(Strict):
    username: str | None = Field(default=None,min_length=3,max_length=64,pattern=r'^[a-zA-Z0-9_.-]+$')
    email: EmailStr | None = Field(default=None,max_length=254)

    @model_validator(mode='after')
    def one_identifier(self):
        if (self.username is None) == (self.email is None): raise ValueError('provide exactly one account identifier')
        return self

class ResetConfirm(Strict):
    token: str = Field(min_length=32,max_length=128)
    new_password: str = Field(min_length=12,max_length=128)

class ProfilePatch(Strict):
    username: str | None = Field(default=None,min_length=3,max_length=64,pattern=r'^[a-zA-Z0-9_.-]+$')
    email: EmailStr | None = Field(default=None,max_length=254)
    password: str | None = Field(default=None,min_length=12,max_length=128)
    otp: str | None = Field(default=None,pattern=r'^\d{6}$')

    @model_validator(mode='after')
    def fields_required(self):
        if self.username is None and self.email is None: raise ValueError('profile fields required')
        if 'email' in self.model_fields_set and self.email is None: raise ValueError('email removal not supported')
        return self

class EmailConfirm(Strict):
    token: str = Field(min_length=32,max_length=128)

class MFAEnrollStart(Strict):
    password: str = Field(min_length=12,max_length=128)
    otp: str = Field(pattern=r'^\d{6}$')

class MFAEnrollConfirm(Strict):
    password: str = Field(min_length=12,max_length=128)
    new_otp: str = Field(pattern=r'^\d{6}$')


class VMUpdate(Strict):
    name: str | None = Field(default=None,min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+$')
    vcpu: int | None = Field(default=None,ge=1,le=32,strict=True)
    ram_mib: int | None = Field(default=None,ge=256,le=65536,strict=True)
    disk_gib: int | None = Field(default=None,ge=1,le=1000,strict=True)

class TicketConsume(Strict):
    ticket: str = Field(min_length=32,max_length=128)

class Sensitive(Strict):
    reason: str = Field(min_length=3,max_length=500)
    password: str = Field(min_length=12,max_length=128)
    otp: str = Field(pattern=r'^\d{6}$')

class TemplateToggle(Sensitive):
    enabled: StrictBool

class CreditChange(Sensitive):
    amount_milli: int = Field(gt=0,le=100000000,strict=True)

class PricingChange(Sensitive):
    rate_milli: int = Field(ge=0,le=1000000,strict=True)

class PricingPlanChange(PricingChange):
    resource_type: Literal['vm','container','image']

class PricingAllocation(Strict):
    vcpu: float = Field(ge=0,le=32,strict=True,allow_inf_nan=False)
    ram_mib: int = Field(ge=0,le=65536,strict=True)
    disk_gib: int = Field(ge=1,le=17000,strict=True)

class Estimate(Strict):
    resource_type: Literal['vm','container','image']
    hours: float | None = Field(default=None,gt=0,le=720,strict=True,allow_inf_nan=False)
    duration_seconds: int | None = Field(default=None,ge=1,le=2592000,strict=True)
    state: Literal['running','paused','stopped'] = 'running'
    allocation: PricingAllocation | None = None
    pricing_version: str | None = Field(default=None,min_length=1,max_length=80)

    @model_validator(mode='after')
    def validate_estimate(self):
        from decimal import Decimal
        if (self.hours is None) == (self.duration_seconds is None):
            raise ValueError('provide exactly one duration')
        if self.hours is not None:
            seconds = Decimal(str(self.hours))*3600
            # Accept fractional hours to whole-second precision; prefer duration_seconds.
            if seconds != seconds.to_integral_value() or seconds < 1: raise ValueError('duration must resolve to whole seconds')
        if self.allocation is None:
            if self.duration_seconds is not None or self.state != 'running': raise ValueError('allocation required for duration or state quote')
        else:
            a=self.allocation
            if self.resource_type == 'image':
                if a.vcpu or a.ram_mib: raise ValueError('image storage only')
            elif a.vcpu <= 0 or a.ram_mib < (256 if self.resource_type=='vm' else 64):
                raise ValueError('compute allocation required')
            elif self.resource_type=='vm' and not a.vcpu.is_integer():
                raise ValueError('VM vCPU must be integral')
        return self

    def seconds(self):
        from decimal import Decimal
        return self.duration_seconds if self.duration_seconds is not None else int(Decimal(str(self.hours))*3600)


class NetworkCreate(Strict):
    name: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+$')

class DiskExpand(Strict):
    disk_gib: int = Field(ge=1,le=1000,strict=True)
