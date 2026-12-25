"""Initialize a dedicated local database, never an existing project database."""
import os, getpass, re, secrets, json
from pathlib import Path
import psycopg
from psycopg import sql
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from backend.database.models import User,Quota,MockWallet
from backend.security.crypto import PH
from cryptography.fernet import Fernet

root=Path(os.environ["CHMOD_STATE_DIR"])
config=root/"config.json"
if config.exists(): settings=json.loads(config.read_text())
else:
    settings={"passwords":{r:secrets.token_hex(32) for r in ("chmod777_app","chmod777_worker")},
              "mfa":Fernet.generate_key().decode(),"container":Fernet.generate_key().decode()}
    fd=os.open(config,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w") as f: json.dump(settings,f)
socket=str(root/"pgsocket")
port=55432
def connection(db="postgres"):
    return psycopg.connect(host=socket,port=port,dbname=db,autocommit=True)
with connection() as c:
    for role,pw in settings["passwords"].items():
        if not c.execute("SELECT 1 FROM pg_roles WHERE rolname=%s",(role,)).fetchone():
            c.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}").format(sql.Identifier(role),sql.Literal(pw)))
    if not c.execute("SELECT 1 FROM pg_database WHERE datname='chmod777_dev'").fetchone():
        c.execute("CREATE DATABASE chmod777_dev")
    c.execute("REVOKE CONNECT ON DATABASE chmod777_dev FROM PUBLIC")
    for role in settings["passwords"]:
        c.execute(sql.SQL("GRANT CONNECT ON DATABASE chmod777_dev TO {}").format(sql.Identifier(role)))
from sqlalchemy.engine import URL
def url(user=None,pw=None):
    return URL.create("postgresql+psycopg",username=user or getpass.getuser(),password=pw,database="chmod777_dev",query={"host":socket,"port":str(port)}).render_as_string(hide_password=False)
os.environ["DATABASE_URL"]=url()
from alembic import command
from alembic.config import Config
command.upgrade(Config("backend/alembic.ini"),"head")
with connection("chmod777_dev") as c:
    for script in ("local-dev-grants.sql","review-dev-grants.sql"):
        c.execute((Path("backend/database")/script).read_text())
engine=create_engine(url(),hide_parameters=True)
with Session(engine) as s,s.begin():
    if "operator_id" not in settings:
        name=input("Create your VM operator username (e.g. yossef): ").strip().lower()
        if not re.fullmatch(r"[a-z0-9_.-]{3,64}",name): raise SystemExit("Invalid username")
        if s.scalar(select(User.id).where(User.username==name)): raise SystemExit("Account exists; choose a new username")
        pw=getpass.getpass("Operator password (12+ characters): ")
        if not 12<=len(pw)<=128 or pw!=getpass.getpass("Confirm password: "): raise SystemExit("Password mismatch or invalid length")
        u=User(username=name,password_hash=PH.hash(pw),role="user",status="active")
        s.add(u);s.flush();s.add(Quota(user_id=u.id));s.add(MockWallet(owner_id=u.id));settings["operator_id"]=u.id
# Save only after transaction commit
config.write_text(json.dumps(settings))
# Optional admin enrollment, same existing backend command.
os.environ["MFA_ENCRYPTION_KEY"]=settings["mfa"]
with Session(engine) as s:
    admin=s.scalar(select(User.id).where(User.role=="admin").limit(1))
if not admin and input("Create administrator now? [y/N] ").strip().lower()=="y":
    from backend.bootstrap_admin import main
    main()
# Export to a private env file, never the console or repo.
import shlex
env={"DATABASE_URL":url("chmod777_app",settings["passwords"]["chmod777_app"]),"MFA_ENCRYPTION_KEY":settings["mfa"],"CONTAINER_SECRET_KEY":settings["container"],"CHMOD_LOCAL_OPERATOR_ID":settings["operator_id"]}
fd=os.open(root/"portal.env",os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
with os.fdopen(fd,"w") as f:
    for k,v in env.items(): f.write("export "+k+"="+shlex.quote(v)+"\n")
