"""Central IPv4 allocator. All allocations must occur in a write transaction."""
from ipaddress import IPv4Network, ip_network

class IPManager:
    def __init__(self, pool: str, excluded: tuple[str, ...] = ()):
        self.pool = IPv4Network(pool)
        private = tuple(map(IPv4Network, ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')))
        if not any(self.pool.subnet_of(p) for p in private) or not 12 <= self.pool.prefixlen <= 24:
            raise ValueError('Pool must be an RFC1918 IPv4 /12 through /24')
        self.excluded = tuple(ip_network(x) for x in excluded)
    def allocate(self, used: list[str]) -> IPv4Network:
        blocked = self.excluded + tuple(map(ip_network, used))
        for subnet in self.pool.subnets(new_prefix=24):
            if not any(subnet.overlaps(x) for x in blocked if x.version == 4):
                return subnet
        raise ValueError('No tenant subnet available')
    @staticmethod
    def addresses(subnet: IPv4Network) -> dict:
        return {'subnet': str(subnet), 'gateway': str(subnet.network_address+1),
                'dhcp_start': str(subnet.network_address+10), 'dhcp_end': str(subnet.network_address+254)}
