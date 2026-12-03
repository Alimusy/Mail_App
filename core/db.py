from datetime import datetime, timezone

from sqlalchemy import (Boolean, Column, DateTime, Integer, String, Text,
                        UniqueConstraint, create_engine)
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
