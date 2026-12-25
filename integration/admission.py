"""Shared allocation admission for the existing local portal."""
from decimal import Decimal, InvalidOperation


def within_quota(quota, snapshot, *, kind=None, cpu=0, ram=0, disk=0):
    if quota is None or kind not in (None, 'vm', 'container'):
        return False
    try:
        vms = snapshot['vms']
        containers = snapshot.get('containers', [])
        rows = vms + containers
        totals = [sum((Decimal(str(r[k])) for r in rows), Decimal(0)) + Decimal(str(extra))
                  for k, extra in [('cpu', cpu), ('ram_mib', ram), ('disk_gib', disk)]]
        if any(not x.is_finite() or x < 0 for x in totals):
            return False
        return (len(vms) + (kind == 'vm') <= quota.vms
                and len(containers) + (kind == 'container') <= quota.containers
                and totals[0] <= min(quota.vcpu, 20)
                and totals[1] <= min(quota.ram_mib, 12288)
                and totals[2] <= quota.disk_gib)
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
        return False
