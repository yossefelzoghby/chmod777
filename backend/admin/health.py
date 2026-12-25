"""Local operator health probe. Uses only restricted application DB identity.
Unlike HTTP admin authorization, this can report unavailable when DB is down.
"""
import os,json
from sqlalchemy import create_engine,text
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from backend.services.health import status

def main():
    url=os.environ.get('DATABASE_URL','')
    if os.getenv('APP_MODE','development')!='development' or not url.startswith('postgresql'):
        raise SystemExit('Local PostgreSQL development only')
    engine=create_engine(url,hide_parameters=True,connect_args={'connect_timeout':3},pool_pre_ping=True)
    try:
        with Session(engine) as s:
            if s.execute(text('SELECT current_user')).scalar_one()!='chmod777_app':
                raise SystemExit('Health probe requires chmod777_app database identity')
            value=status(s)
            print(json.dumps(value))
            return 0 if value['worker']=='healthy' else 1
    except SQLAlchemyError:
        print(json.dumps({'mock':True,'database':'unavailable','worker':'unknown'}))
        return 1
    finally:engine.dispose()

if __name__=='__main__':raise SystemExit(main())
