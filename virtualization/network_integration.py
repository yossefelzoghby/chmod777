"""Opt-in bridge for the trusted Libvirt lifecycle worker; never a public API."""
from contextlib import contextmanager
from xml.etree import ElementTree as ET
from ipaddress import IPv4Address
from networking.network_manager import TrustedContext as NetworkContext
from .validators import VMError, require_active
from .real_domain_security import parse_domain


def owner_context(vm, context):
    actor = require_active(context)
    if actor != vm['owner_id']:
        raise VMError('NETWORK_FORBIDDEN', 'Network operations require the tenant owner.')
    return NetworkContext(actor, True, context.permissions, context.audit_reason)


def attach_approved_nic(adapter, vm, xml, context):
    trusted = owner_context(vm, context)
    nic = ET.fromstring(adapter.attach_vm_network(vm['vm_id'], vm['network_id'], trusted))
    mac, source, port, filt = (nic.find(k) for k in ('mac', 'source', 'port', 'filterref'))
    if (nic.tag != 'interface' or nic.get('type') != 'network'
            or any(x is None for x in (mac, source, port, filt))
            or mac.get('address') != vm['mac'] or source.get('network') != vm['network_ref']
            or port.get('isolated') != 'yes' or filt.get('filter') != 'clean-traffic'
            or set(x.tag for x in nic) != {'mac','source','model','port','filterref'}
            or len(nic) != 5):
        raise VMError('NETWORK_FORBIDDEN', 'Approved NIC does not match VM identity.')
    params = list(filt)
    if len(params) != 1 or params[0].tag != 'parameter' or params[0].get('name') != 'IP':
        raise VMError('NETWORK_FORBIDDEN', 'Fixed IP filter required.')
    IPv4Address(params[0].get('value'))
    root = parse_domain(xml, vm['vm_id'])
    devices = root.find('devices')
    old = devices.findall('interface')
    if len(old) != 1 or old[0].find('model').get('type') != nic.find('model').get('type'):
        raise VMError('NETWORK_FORBIDDEN', 'NIC model differs from approved template.')
    devices.remove(old[0]); devices.append(nic)
    return ET.tostring(root, encoding='unicode')


@contextmanager
def admission(adapter, vm, context):
    trusted = owner_context(vm, context)
    with adapter.admit_vm_start(vm['vm_id'], trusted) as result:
        if (result.get('vm_id') != vm['vm_id'] or result.get('network_id') != vm['network_id']
                or result.get('mac') != vm['mac'] or result.get('simulated') is not False):
            raise VMError('NETWORK_FORBIDDEN', 'Live admission identity mismatch.')
        yield result
