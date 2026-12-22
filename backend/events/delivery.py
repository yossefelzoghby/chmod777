"""Private durable event handoff. Caller must authenticate Member 4 worker.
Consumer must atomically deduplicate event_id with its ledger transaction before ACK.
No public endpoint, no charging logic. Replay after interruption is expected.
"""
from typing import Protocol
from sqlalchemy import select
from backend.database.models import UsageEvent, BillingDelivery
from backend.events.contract import serialize_usage

class BillingConsumer(Protocol):
    def consume(self,event:dict) -> bool: ...

def pending_events(s,limit=100):
    if not 1<=limit<=1000: raise ValueError('invalid batch size')
    return [serialize_usage(e) for e in s.scalars(select(UsageEvent).where(~UsageEvent.id.in_(select(BillingDelivery.event_id))).order_by(UsageEvent.resource_id,UsageEvent.source_sequence.asc().nulls_first(),UsageEvent.occurred_at,UsageEvent.id).limit(limit))]

def acknowledge(s,event_id):
    if not s.get(UsageEvent,event_id): raise ValueError('unknown event')
    # Serializes competing acknowledgements without changing ledger state.
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sq_insert
    insert=pg_insert if s.bind.dialect.name=='postgresql' else sq_insert
    s.execute(insert(BillingDelivery).values(event_id=event_id).on_conflict_do_nothing(index_elements=['event_id']))

def deliver_batch(factory,consumer,limit=100):
    """Private worker: consumer confirms durable commit before the ACK is written.
    No ACK on exception/False; replay is safe only with the required consumer deduplication.
    """
    with factory() as s: events=pending_events(s,limit)
    delivered=0
    blocked=set()
    for event in events:
        if event['resource_id'] in blocked: continue
        if consumer.consume(event):
            with factory.begin() as s: acknowledge(s,event['event_id'])
            delivered+=1
        else: blocked.add(event['resource_id'])
    return delivered
