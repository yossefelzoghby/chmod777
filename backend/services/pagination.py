"""Stable, bounded offset pagination over tenant-scoped queries."""
from fastapi import Query

def page_params(offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100)):
    return offset,limit

def metadata(offset,limit,more):
    return {'offset':offset,'limit':limit,'has_more':more,'next_offset':offset+limit if more else None}

def page(s,query,params):
    offset,limit=params
    rows=list(s.scalars(query.offset(offset).limit(limit+1)))
    return rows[:limit],metadata(offset,limit,len(rows)>limit)

def response(request,out,rows,info):
    return {**out(request,rows),'pagination':info}
