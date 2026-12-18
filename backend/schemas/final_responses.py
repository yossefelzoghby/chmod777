"""Typed frontend-facing envelopes for final independent contracts."""
from typing import Literal
from pydantic import BaseModel
from backend.schemas.resources import PricingAllocation

class AccountData(BaseModel):
    id: str
    username: str
    role: Literal['user','admin']
    status: Literal['active','inactive','deleted']
    created_at: str
    last_login: str | None
    email: str | None
    email_verified: bool
    mfa_enrolled: bool

class AccountResponse(BaseModel):
    data: AccountData
    request_id: str

class EstimateData(BaseModel):
    mock: bool
    billable: bool
    estimated_milli: int
    estimated_ct: str
    unit: Literal['mCT']
    resource_type: Literal['vm','container','image']
    state: Literal['running','paused','stopped']
    duration_seconds: int
    hours: float
    allocation: PricingAllocation | None
    pricing_version: str
    applicable_rates: dict[str,int]
    hourly_milli: str
    rounding: str
    pricing_mode: Literal['legacy_flat_mock','allocation_mock']

class EstimateResponse(BaseModel):
    data: EstimateData
    request_id: str

class WalletData(BaseModel):
    mock: bool
    balance_milli: int
    initial_credit_milli: int
    unit: Literal['mCT']
    balance_ct: str
    initial_credit_ct: int
    mct_per_ct: int

class WalletResponse(BaseModel):
    data: WalletData
    request_id: str

class AllocationRates(BaseModel):
    cpu_milli_per_vcpu_hour: int
    ram_milli_per_gib_hour: int
    storage_milli_per_gib_hour: int

class PlanData(BaseModel):
    resource_type: Literal['vm','container','image']
    rate_milli: int
    pricing_version: str
    rates_by_state: dict[Literal['running','paused','stopped'],AllocationRates]
    policy: str

class PlansData(BaseModel):
    mock: bool
    unit: Literal['mCT/hour']
    credit_unit: Literal['mCT']
    mct_per_ct: int
    plans: list[PlanData]

class PlansResponse(BaseModel):
    data: PlansData
    request_id: str
