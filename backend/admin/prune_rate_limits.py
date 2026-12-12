"""Offline operator maintenance of expired one-minute rate buckets only."""
import os
from sqlalchemy import create_engine,delete
from sqlalchemy.orm import Session
from backend.database.models import RateBucket, now

def prune(s,epoch=None):
    cutoff=(now() if epoch is None else epoch)//60-1440
    return s.execute(delete(RateBucket).where(RateBucket.window<cutoff)).rowcount

def main():
    if input('Prune rate buckets older than 24 hours? Type PRUNE: ')!='PRUNE': return
    e=create_engine(os.environ['DATABASE_URL'],hide_parameters=True)
    try:
        with Session(e) as s,s.begin(): n=prune(s)
        print('Expired rate buckets removed:',n)
    finally: e.dispose()
if __name__=='__main__': main()
