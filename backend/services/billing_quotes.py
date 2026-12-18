"""Mock frontend quote adapter, NOT a ledger or charging engine.

All monetary quantities are integer mCT (1 CT = 1,000 mCT).
Rates are illustrative fixture policy pending Member 4 acceptance.
"""
from decimal import Decimal, ROUND_CEILING

INITIAL_CREDIT_MILLI = 1_000_000
DEFAULT_BASE = {'vm': 1000, 'container': 500, 'image': 100}
STATES = ('running', 'paused', 'stopped')

def rates(base, kind, state):
    # Explicit hypothetical rates. Stopped: storage only; paused: RAM + storage.
    return {
        'cpu_milli_per_vcpu_hour': base if kind != 'image' and state == 'running' else 0,
        'ram_milli_per_gib_hour': base // 4 if kind != 'image' and state in ('running','paused') else 0,
        'storage_milli_per_gib_hour': base // 100,
    }

def plan(kind, base, version):
    return {'resource_type': kind, 'rate_milli': base,
            'pricing_version': f'mock-allocation-v1:{kind}:{version}',
            'rates_by_state': {state: rates(base, kind, state) for state in STATES},
            'policy': 'illustrative_mock_not_billable'}

def quote(kind, base, version, seconds, state, allocation=None):
    p = plan(kind, base, version)
    if allocation is None:
        # Legacy clients send hours only. No implied allocation or real charge.
        applicable = {'flat_milli_per_hour': base}
        hourly = Decimal(base)
        mode = 'legacy_flat_mock'
    else:
        applicable = p['rates_by_state'][state]
        hourly = (Decimal(str(allocation['vcpu'])) * applicable['cpu_milli_per_vcpu_hour']
                  + Decimal(allocation['ram_mib']) / 1024 * applicable['ram_milli_per_gib_hour']
                  + Decimal(allocation['disk_gib']) * applicable['storage_milli_per_gib_hour'])
        mode = 'allocation_mock'
    milli = int((hourly * Decimal(seconds) / 3600).to_integral_value(rounding=ROUND_CEILING))
    return {'mock': True, 'billable': False, 'estimated_milli': milli, 'estimated_ct': format(Decimal(milli)/1000, 'f'),
            'unit': 'mCT', 'resource_type': kind, 'state': state, 'duration_seconds': seconds,
            'hours': seconds / 3600, 'allocation': allocation, 'pricing_version': p['pricing_version'],
            'applicable_rates': applicable, 'hourly_milli': format(hourly, 'f'),
            'rounding': 'ceil_to_mCT_once', 'pricing_mode': mode}
