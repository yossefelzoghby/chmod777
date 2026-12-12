"""Proposed durable billing-event serialization, not a billing engine.
Delivery, deduplication and wallet/ledger transactions belong to Member 4.
"""
from datetime import datetime, timezone

VERSION = '1.0'

def serialize_usage(event):
    return {'schema_version':VERSION,'event_id':event.id,'owner_id':event.owner_id,
            'resource_id':event.resource_id,'resource_type':event.resource_type,
            'event_type':event.event_type,'occurred_at':datetime.fromtimestamp(event.occurred_at,timezone.utc).isoformat(),
            'state_before':event.state_before,'state_after':event.state_after,
            'allocation':dict(event.allocation),'reconciliation':{'job_id':event.job_id,'source_sequence':event.source_sequence,'legacy_order_unknown':event.source_sequence is None}}
