"""Produce deterministic Libvirt configuration previews; no host mutation."""
from xml.etree.ElementTree import Element, SubElement, tostring
from ipaddress import IPv4Network

class IsolationManager:
    @staticmethod
    def network_xml(network: dict) -> str:
        root = Element('network')
        SubElement(root,'name').text = network['libvirt_name']
        SubElement(root,'uuid').text = network['network_id']
        SubElement(root,'forward', {'mode':'nat'})
        SubElement(root,'bridge', {'name':network['bridge'], 'stp':'on','delay':'0'})
        SubElement(root,'domain', {'name':network['libvirt_name']+'.internal','localOnly':'yes'})
        ip = SubElement(root,'ip', {'address':network['gateway'], 'netmask':str(IPv4Network(network['subnet']).netmask)})
        dhcp = SubElement(ip,'dhcp')
        SubElement(dhcp,'range', {'start':network['dhcp_start'], 'end':network['dhcp_end']})
        return tostring(root,encoding='unicode')
