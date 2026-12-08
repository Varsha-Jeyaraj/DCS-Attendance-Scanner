"""Database: connection, tables and sessions.

The connection is set by DATABASE_URL. Use PostgreSQL in production, for example
    postgresql://attendance:secret@db-host:5432/attendance
Without DATABASE_URL the app uses a local SQLite file (data/attendance.db),
which is fine for development on one machine.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import date, datetime, timezone
from functools import lru_cache
from typing import Iterator, Optional

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from config import get_secret

DEFAULT_SQLITE_PATH = os.path.join("data", "attendance.db")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="user")  # "user" or "admin"
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(254), default="")
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    password_changed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class AuditEvent(Base):
    """Who did what, and when. Rows are only ever added."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(254), default="")  # email, or "system"
    action: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str] = mapped_column(String(254), default="")
    details: Mapped[str] = mapped_column(Text, default="")


class Submission(Base):
    """One saved attendance sheet. Also a backup of what was written to Google Sheets."""

    __tablename__ = "attendance_submissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    course_code: Mapped[str] = mapped_column(String(32), index=True)
    session_type: Mapped[str] = mapped_column(String(32))
    session_date: Mapped[date] = mapped_column(Date, index=True)
    session_time: Mapped[str] = mapped_column(String(16))
    hours: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    present_count: Mapped[int] = mapped_column(Integer, default=0)
    absent_count: Mapped[int] = mapped_column(Integer, default=0)
    unmatched: Mapped[str] = mapped_column(Text, default="")  # reg. nos. not found in the sheet, comma-separated
    academic_year: Mapped[str] = mapped_column(String(9), default="", server_default="", index=True)
    semester: Mapped[str] = mapped_column(String(1), default="", server_default="")
    saved_by: Mapped[str] = mapped_column(String(254))
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    marks: Mapped[list["Mark"]] = relationship(back_populates="submission", cascade="all, delete-orphan")


class Mark(Base):
    __tablename__ = "attendance_marks"
    __table_args__ = (UniqueConstraint("submission_id", "reg_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("attendance_submissions.id", ondelete="CASCADE"), index=True)
    reg_no: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(4))  # "P" or "Ab"

    submission: Mapped[Submission] = relationship(back_populates="marks")


class Setting(Base):
    """Key/value settings that admins change in the app, such as the current academic year."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    updated_by: Mapped[str] = mapped_column(String(254), default="")


class Course(Base):
    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True)  # e.g. CSC101S3
    title: Mapped[str] = mapped_column(String(200))
    level: Mapped[int] = mapped_column(Integer)  # 1-4
    stream: Mapped[str] = mapped_column(String(1))  # S, G, M or X
    credits: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)  # offered: shown in the scan form

    lecturers: Mapped[list["CourseLecturer"]] = relationship(back_populates="course", cascade="all, delete-orphan")


class Staff(Base):
    __tablename__ = "staff"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(32), default="")  # Prof., Dr., Mr., Ms., ...
    name: Mapped[str] = mapped_column(String(120))  # e.g. M. Siyamalan
    short_code: Mapped[str] = mapped_column(String(16), default="", server_default="")  # initials used in the timetable, e.g. AR
    designation: Mapped[str] = mapped_column(String(200), default="")
    category: Mapped[str] = mapped_column(String(32), default="Lecturer")
    email: Mapped[str] = mapped_column(String(254), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    courses: Mapped[list["CourseLecturer"]] = relationship(back_populates="staff", cascade="all, delete-orphan")

    @property
    def display_name(self) -> str:
        return f"{self.title} {self.name}".strip()


class CourseLecturer(Base):
    """Who teaches a course in a given academic year. A course can have several lecturers."""

    __tablename__ = "course_lecturers"
    __table_args__ = (UniqueConstraint("course_id", "staff_id", "academic_year"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    staff_id: Mapped[int] = mapped_column(ForeignKey("staff.id", ondelete="CASCADE"), index=True)
    academic_year: Mapped[str] = mapped_column(String(9), index=True)  # e.g. 2025/2026

    course: Mapped[Course] = relationship(back_populates="lecturers")
    staff: Mapped[Staff] = relationship(back_populates="courses")


class Term(Base):
    """Details of one semester: when it runs and where its timetable is."""

    __tablename__ = "terms"
    __table_args__ = (UniqueConstraint("academic_year", "semester"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    academic_year: Mapped[str] = mapped_column(String(9))
    semester: Mapped[str] = mapped_column(String(1))
    start_date: Mapped[Optional[date]] = mapped_column(Date)
    end_date: Mapped[Optional[date]] = mapped_column(Date)
    timetable_sheet: Mapped[str] = mapped_column(String(300), default="")  # Google Sheet link or ID
    timetable_tabs: Mapped[str] = mapped_column(String(300), default="")  # comma-separated; empty = all tabs
    # Attendance Google Sheet ID of each level this term (both streams of a level share one sheet).
    attendance_sheet_1: Mapped[str] = mapped_column(String(200), default="", server_default="")
    attendance_sheet_2: Mapped[str] = mapped_column(String(200), default="", server_default="")
    attendance_sheet_3: Mapped[str] = mapped_column(String(200), default="", server_default="")
    attendance_sheet_4: Mapped[str] = mapped_column(String(200), default="", server_default="")
    updated_by: Mapped[str] = mapped_column(String(254), default="")


class SessionExemption(Base):
    """A timetabled session that did not take place (holiday, cancelled), so no attendance is expected.

    course_code holds the timetable entry label; "*" means every session on that date.
    """

    __tablename__ = "session_exemptions"
    __table_args__ = (UniqueConstraint("session_date", "course_code", "start_time"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    session_date: Mapped[date] = mapped_column(Date, index=True)
    course_code: Mapped[str] = mapped_column(String(64))  # timetable entry, e.g. "1G & 1S · AR"
    start_time: Mapped[str] = mapped_column(String(16), default="")  # "" with "*" for a whole day
    reason: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(254), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)



class TimetableVersion(Base):
    """A copy of the timetable as read on a date. The sheet is edited during the semester,
    so each past day is checked against the version that applied then."""

    __tablename__ = "timetable_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    academic_year: Mapped[str] = mapped_column(String(9), index=True)
    semester: Mapped[str] = mapped_column(String(1))
    effective_from: Mapped[date] = mapped_column(Date)
    entries: Mapped[str] = mapped_column(Text)  # JSON
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def database_url() -> str:
    url = str(get_secret("DATABASE_URL", "") or "").strip()
    if not url:
        os.makedirs(os.path.dirname(DEFAULT_SQLITE_PATH), exist_ok=True)
        return f"sqlite:///{DEFAULT_SQLITE_PATH}"
    # Hosting providers often give "postgres://" or "postgresql://"; use the psycopg 3 driver.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    url = database_url()
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(conn, _record):
            cur = conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()
    else:
        engine = create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    return engine


def _add_missing_columns(engine: Engine):
    """Add columns that newer versions of the app define to tables created by older versions.

    create_all() creates missing tables but never changes existing ones. New columns
    must have a server_default (or be nullable) for this to work.
    """
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                ddl = f'ALTER TABLE {table.name} ADD COLUMN {column.name} {column.type.compile(engine.dialect)}'
                if column.server_default is not None:
                    ddl += f" DEFAULT '{column.server_default.arg}'"
                conn.execute(text(ddl))


@lru_cache(maxsize=1)
def _session_factory() -> sessionmaker:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    """A transaction: committed on success, rolled back on error."""
    session = _session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def describe_database() -> str:
    """The database in use, without the password, for logs and the CLI."""
    return get_engine().url.render_as_string(hide_password=True)
