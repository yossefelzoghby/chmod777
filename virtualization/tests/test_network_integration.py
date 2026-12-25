from contextlib import contextmanager
from uuid import uuid4
from xml.etree import ElementTree as ET
from unittest.mock import Mock
import pytest
from networking.linux_network_worker import TenantPlan, Reservation
from virtualization.validators import TrustedContext, VMError
from virtualization.network_integration import attach_approved_nic, admission

@pytest.fixture
def setup():
    vm_id, owner, network = (str(uuid4()) for _ in range(3))
    mac = '52:54:00:01:02:03'
    plan = TenantPlan(network, owner, '10.240.1.0/24', (Reservation(vm_id, mac, '10.240.1.10'),))
    vm = dict(vm_id=vm_id, owner_id=owner, network_id=network, network_ref=plan.name, mac=mac)
    xml = f'<domain type="kvm"><name>vm-{vm_id}</name><uuid>{vm_id}</uuid><devices><interface type="network"><model type="virtio"/></interface></devices><seclabel type="dynamic" model="apparmor"/></domain>'
    adapter = Mock()
    adapter.attach_vm_network.return_value = plan.interface_xml(vm_id)
    return vm, xml, adapter, TrustedContext(owner)

def test_attach(setup):
    vm, xml, adapter, ctx = setup
    root = ET.fromstring(attach_approved_nic(adapter, vm, xml, ctx))
    assert root.find('./devices/interface/filterref/parameter').get('value') == '10.240.1.10'
    assert root.find('./devices/interface/port').get('isolated') == 'yes'

def test_wrong_owner(setup):
    vm, xml, adapter, ctx = setup
    with pytest.raises(VMError):
        attach_approved_nic(adapter, vm, xml, TrustedContext(str(uuid4())))
    adapter.attach_vm_network.assert_not_called()

def test_wrong_mac(setup):
    vm, xml, adapter, ctx = setup
    vm['mac'] = '52:54:00:00:00:01'
    with pytest.raises(VMError):
        attach_approved_nic(adapter, vm, xml, ctx)

def test_admission_lock(setup):
    vm, xml, adapter, ctx = setup
    events = []
    @contextmanager
    def lock(*args):
        events.append('locked')
        yield {**vm, 'simulated': False}
        events.append('released')
    adapter.admit_vm_start.side_effect = lock
    with admission(adapter, vm, ctx):
        assert events == ['locked']
        events.append('start')
    assert events == ['locked', 'start', 'released']

def test_admission_mismatch(setup):
    vm, xml, adapter, ctx = setup
    @contextmanager
    def lock(*args):
        yield {**vm, 'simulated': True}
    adapter.admit_vm_start.side_effect = lock
    with pytest.raises(VMError):
        with admission(adapter, vm, ctx):
            pytest.fail('must not start')
