from datetime import datetime, timezone

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()

class NetworkMonitor:
    @staticmethod
    def metrics(network: dict) -> dict:
        return {'network_id':network['network_id'], 'timestamp':utc_now(), 'interface':network['bridge'],
                'interface_status':'unavailable','rx_bytes':None,'tx_bytes':None,'simulated':True}
    @staticmethod
    def host() -> dict:
        return {'timestamp':utc_now(),'private_ips':None,'interfaces':None,'simulated':True}
