from datetime import datetime, timezone

from sqlalchemy import (Boolean, Column, DateTime, ForeignKey, Integer, String, Text,
                        UniqueConstraint, create_engine, inspect, text)
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()
STATUSES = ["available", "delivered", "cooling", "pending_deactivation"]


def utcnow():
    return datetime.now(timezone.utc)


class Address(Base):
    __tablename__ = "addresses"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    label = Column(String(80), default="", index=True)
    status = Column(String(30), default="available", index=True)
    note = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    status_changed_at = Column(DateTime(timezone=True), default=utcnow)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    cool_until = Column(DateTime(timezone=True), nullable=True, index=True)
    psn_id = Column(String(40), default="")
    password_enc = Column(Text, default="")
    totp_enc = Column(Text, default="")
    account_created_at = Column(DateTime(timezone=True), nullable=True)


class Game(Base):
    """A game folder. Accounts can sit in several folders."""
    __tablename__ = "games"
    id = Column(Integer, primary_key=True)
    name = Column(String(80), nullable=False)
    key = Column(String(80), unique=True, index=True, nullable=False)  # lower case, for matching
    created_at = Column(DateTime(timezone=True), default=utcnow)


class AccountGame(Base):
    __tablename__ = "account_games"
    address_id = Column(Integer, ForeignKey("addresses.id", ondelete="CASCADE"), primary_key=True)
    game_id = Column(Integer, ForeignKey("games.id", ondelete="CASCADE"), primary_key=True, index=True)


class Sale(Base):
    """One account handed to one customer."""
    __tablename__ = "sales"
    id = Column(Integer, primary_key=True)
    address_id = Column(Integer, ForeignKey("addresses.id", ondelete="SET NULL"), nullable=True, index=True)
    email = Column(String(255), default="", index=True)   # kept even if the account is deleted later
    games = Column(String(400), default="")                 # what the account held when sold
    customer = Column(String(120), default="", index=True)
    phone = Column(String(40), default="", index=True)
    price = Column(Integer, default=0)                      # naira
    note = Column(Text, default="")
    sold_at = Column(DateTime(timezone=True), default=utcnow, index=True)


class BackupCode(Base):
    """One of an account's one-time backup codes (stored encrypted)."""
    __tablename__ = "backup_codes"
    id = Column(Integer, primary_key=True)
    address_id = Column(Integer, ForeignKey("addresses.id", ondelete="CASCADE"), index=True)
    position = Column(Integer, default=0)
    code_enc = Column(Text, nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    note = Column(String(200), default="")


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("msgkey", name="uq_msgkey"),)
    id = Column(Integer, primary_key=True)
    msgkey = Column(String(400), nullable=False)  # Message-ID header, or folder:uid
    folder = Column(String(60), default="INBOX")
    to_addr = Column(String(255), index=True)
    from_addr = Column(String(300), default="")
    subject = Column(String(600), default="")
    text = Column(Text, default="")
    code = Column(String(20), default="")
    received_at = Column(DateTime(timezone=True), default=utcnow, index=True)


class Meta(Base):
    __tablename__ = "meta"
    key = Column(String(120), primary_key=True)
    value = Column(Text, default="")


def make_session_factory(url: str):
    # Accept any Postgres URL form (Neon gives several) and use the psycopg 3 driver.
    for prefix in ("postgresql+psycopg2://", "postgresql+psycopg://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
            break
    args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, pool_pre_ping=True, connect_args=args)
    Base.metadata.create_all(engine)
    migrate(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_meta(s, key, default=""):
    row = s.get(Meta, key)
    return row.value if row else default


def set_meta(s, key, value):
    row = s.get(Meta, key)
    if row:
        row.value = str(value)
    else:
        s.add(Meta(key=key, value=str(value)))


# New columns added after the first release. create_all() does not alter tables
# that already exist, so add them by hand on existing databases.
_NEW_COLUMNS = {"addresses": {
    "delivered_at": "TIMESTAMP", "cool_until": "TIMESTAMP",
    "psn_id": "VARCHAR(40) DEFAULT ''", "password_enc": "TEXT DEFAULT ''", "totp_enc": "TEXT DEFAULT ''",
    "account_created_at": "TIMESTAMP",
}}


def migrate(engine):
    pg = engine.dialect.name == "postgresql"
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, cols in _NEW_COLUMNS.items():
            have = {c["name"] for c in insp.get_columns(table)}
            for name, sqltype in cols.items():
                if name not in have:
                    t = "TIMESTAMP WITH TIME ZONE" if (pg and sqltype == "TIMESTAMP") else sqltype
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {t}"))


def storage_info(session):
    """Database size in bytes on Postgres, or None elsewhere."""
    if session.bind.dialect.name != "postgresql":
        return None
    return session.execute(text("SELECT pg_database_size(current_database())")).scalar()


OUR_TABLES = {"addresses", "messages", "meta", "games", "account_games", "sales", "backup_codes"}


def other_tables(session):
    """Tables in this database that belong to some other app."""
    return sorted(set(inspect(session.bind).get_table_names()) - OUR_TABLES)


def encrypt_old_messages(session, vault, batch: int = 300) -> int:
    """Encrypt email copies saved before encryption was switched on."""
    if not vault.ready:
        return 0
    rows = (session.query(Message).filter(Message.text != "", ~Message.text.like("enc:%"))
            .limit(batch).all())
    for m in rows:
        m.text = vault.lock_text(m.text)
    session.commit()
    return len(rows)


def purge_old_messages(session, days: int) -> int:
    """Delete the app's copies of emails older than `days`. The inbox keeps the originals."""
    from datetime import timedelta
    if days <= 0:
        return 0
    n = (session.query(Message).filter(Message.received_at < utcnow() - timedelta(days=days))
         .delete(synchronize_session=False))
    session.commit()
    return n


def key_check(session, vault, sample: int = 25) -> tuple[int, int]:
    """(saved secrets checked, how many the current SECRET_KEY cannot open)."""
    rows = (session.query(Address.password_enc).filter(Address.password_enc != "", Address.password_enc.isnot(None))
            .order_by(Address.id.desc()).limit(sample).all())
    tokens = [t for (t,) in rows]
    if not vault.ready:
        return len(tokens), len(tokens)
    return len(tokens), sum(1 for t in tokens if not vault.can_read(t))
