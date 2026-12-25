import pytest
from alembic.config import Config
from alembic import command
from sqlalchemy import create_engine, inspect, text
from backend.database.models import Base

def test_migration_upgrade_downgrade_reapply(tmp_path,monkeypatch):
    url='sqlite:///'+str(tmp_path/'drill.sqlite')
    monkeypatch.setenv('DATABASE_URL',url)
    cfg=Config('backend/alembic.ini')
    command.upgrade(cfg,'2c9dc95b4cdf')
    command.upgrade(cfg,'head')
    engine=create_engine(url)
    try:
        def verify():
            i=inspect(engine)
            assert set(i.get_table_names())==set(Base.metadata.tables)|{'alembic_version'}
            assert len(i.get_check_constraints('resources'))==2
            assert len(i.get_check_constraints('remote_sessions'))==4
            with engine.connect() as c: assert c.execute(text('SELECT count(*) FROM os_templates')).scalar_one()==13
        verify();command.check(cfg)
        command.downgrade(cfg,'2c9dc95b4cdf')
        assert 'os_templates' not in inspect(engine).get_table_names()
        assert len(inspect(engine).get_check_constraints('resources'))==2
        command.upgrade(cfg,'head');verify();command.check(cfg)
    finally: engine.dispose()
