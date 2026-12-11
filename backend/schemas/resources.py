from pydantic import BaseModel, ConfigDict, Field, StrictBool
from typing import Literal
from uuid import UUID

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')

class VMCreate(Strict):
    name: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+$')
    os: Literal['ubuntu-24.04','debian-12']
    vcpu: int = Field(ge=1,le=32,strict=True)
    ram_mib: int = Field(ge=256,le=65536,strict=True)
    disk_gib: int = Field(ge=1,le=1000,strict=True)
    hostname: str = Field(min_length=1,max_length=63,pattern=r'^[a-zA-Z0-9][a-zA-Z0-9-]*$')
    access_method: Literal['ssh','vnc'] = 'ssh'
    # Only public SSH keys. No plaintext guest passwords or arbitrary commands.
    ssh_public_key: str | None = Field(default=None,max_length=4096,pattern=r'^ssh-(ed25519|rsa) [A-Za-z0-9+/=]+(?: [^\r\n]*)?$')

class ContainerCreate(Strict):
    name: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+$')
    image_id: UUID
    cpu_limit: float = Field(gt=0,le=32,allow_inf_nan=False)
    ram_mib: int = Field(ge=64,le=65536,strict=True)
    disk_gib: int = Field(ge=1,le=1000,strict=True)

class DockerfileCreate(Strict):
    name: str = Field(min_length=1,max_length=100,pattern=r'^[a-zA-Z0-9_.-]+$')
    content: str = Field(min_length=1,max_length=65536)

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
    username: str = Field(min_length=3,max_length=64,pattern=r'^[a-zA-Z0-9_.-]+$')

class ResetConfirm(Strict):
    token: str = Field(min_length=32,max_length=128)
    new_password: str = Field(min_length=12,max_length=128)

class ProfilePatch(Strict):
    username: str = Field(min_length=3,max_length=64,pattern=r'^[a-zA-Z0-9_.-]+$')
