"""Pure policy model, NOT an installed packet filter."""
from ipaddress import ip_address, ip_network
from dataclasses import dataclass

@dataclass(frozen=True)
class FirewallPolicy:
    management: tuple[str, ...]
    approved_egress: tuple[str, ...] = ()
    same_tenant: bool = False
    def __post_init__(self):
        for item in self.management + self.approved_egress:
            ip_network(item)

class FirewallManager:
    def __init__(self, policy: FirewallPolicy):
        self.policy = policy
    def allows(self, *, network: dict, source: str, source_mac: str, assigned_ip: str,
               assigned_mac: str, destination: str, protocol: str, port: int,
               tenant_subnets: tuple[str,...], host_addresses: tuple[str,...] = ()) -> bool:
        """Model new guest-originated IPv4 flows only. Not DHCP bootstrap or L2 enforcement."""
        try:
            src, dst = ip_address(source), ip_address(destination)
            subnet = ip_network(network['subnet'])
            if src.version != 4 or dst.version != 4 or src not in subnet:
                return False
            if src != ip_address(assigned_ip) or source_mac.lower() != assigned_mac.lower():
                return False
            if not isinstance(port,int) or not 1 <= port <= 65535 or protocol not in ('tcp','udp'):
                return False
            if dst.is_multicast or dst.is_loopback or dst.is_link_local or dst.is_unspecified:
                return False
            if dst == ip_address(network['gateway']):
                return protocol in ('tcp','udp') and port == 53
            if any(dst == ip_address(x) for x in host_addresses):
                return False
            if any(dst in ip_network(x) for x in self.policy.management):
                return False
            if dst in subnet:
                return self.policy.same_tenant and dst not in (subnet.network_address,subnet.broadcast_address)
            if any(dst in ip_network(x) for x in tenant_subnets):
                return False
            return any(dst in ip_network(x) for x in self.policy.approved_egress)
        except (ValueError, KeyError, AttributeError, TypeError):
            return False
