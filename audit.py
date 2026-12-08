"""Audit log and the history of saved attendance."""
from __future__ import annotations

from datetime import date
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from db import AuditEvent, Mark, Submission, session_scope

# Action names shown on the Activity page.
ACTION_LABELS = {
    "login": "Signed in",
    "login_failed": "Failed sign-in",
    "account_locked": "Account locked",
    "logout": "Signed out",
    "password_changed": "Changed password",
    "user_added": "Added user",
    "password_reset": "Reset password",
    "user_disabled": "Disabled user",
    "user_enabled": "Enabled user",
    "role_changed": "Changed role",
    "admin_bootstrapped": "Created first admin",
    "attendance_saved": "Saved attendance",
    "term_changed": "Changed academic term",
    "courses_loaded": "Loaded courses",
    "course_added": "Added course",
    "course_updated": "Updated course",
    "course_deleted": "Deleted course",
    "staff_loaded": "Loaded staff",
    "staff_added": "Added staff",
    "staff_updated": "Updated staff",
    "staff_deleted": "Deleted staff",
    "lecturers_assigned": "Assigned lecturers",
    "lecturers_copied": "Copied lecturers",
    "term_details_changed": "Changed term details",
    "reminder_time_changed": "Changed reminder time",
    "session_not_held": "Marked session not held",
    "session_not_held_removed": "Removed 'not held' mark",
}


def record(session: Session, actor: str, action: str, target: str = "", details: str = ""):
    """Add an event inside an existing transaction."""
    session.add(AuditEvent(actor=actor or "", action=action, target=target or "", details=details or ""))


def log(actor: str, action: str, target: str = "", details: str = ""):
    with session_scope() as s:
        record(s, actor, action, target, details)


def recent_events(limit: int = 200, action: Optional[str] = None, actor: Optional[str] = None) -> list[dict]:
    with session_scope() as s:
        q = select(AuditEvent).order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(limit)
        if action:
            q = q.where(AuditEvent.action == action)
        if actor:
            q = q.where(AuditEvent.actor == actor)
        return [
            {
                "time": e.created_at,
                "actor": e.actor,
                "action": ACTION_LABELS.get(e.action, e.action),
                "target": e.target,
                "details": e.details,
            }
            for e in s.scalars(q)
        ]


def save_submission(
    *,
    course_code: str,
    session_type: str,
    session_date: date,
    session_time: str,
    academic_year: str,
    semester: str,
    records: dict[str, str],
    unmatched: list[str],
    saved_by: str,
    hours: int = 1,
) -> int:
    """Store a copy of the attendance that was written to Google Sheets. Returns the submission id."""
    present = sum(1 for v in records.values() if v == "P")
    with session_scope() as s:
        sub = Submission(
            course_code=course_code,
            session_type=session_type,
            session_date=session_date,
            session_time=session_time,
            hours=hours,
            academic_year=academic_year,
            semester=semester,
            present_count=present,
            absent_count=len(records) - present,
            unmatched=", ".join(unmatched),
            saved_by=saved_by,
            marks=[Mark(reg_no=reg, status=status) for reg, status in records.items()],
        )
        s.add(sub)
        s.flush()
        details = f"{academic_year} sem {semester}, {session_type}, {session_date:%d/%m/%Y} {session_time} ({hours} h): {present} present, {len(records) - present} absent"
        if unmatched:
            details += f"; {len(unmatched)} not found in sheet"
        record(s, saved_by, "attendance_saved", course_code, details)
        return sub.id


def list_submissions(
    course_code: Optional[str] = None,
    start: Optional[date] = None,
    end: Optional[date] = None,
    saved_by: Optional[str] = None,
    academic_year: Optional[str] = None,
    limit: int = 500,
) -> list[dict]:
    with session_scope() as s:
        q = select(Submission).order_by(Submission.session_date.desc(), Submission.saved_at.desc()).limit(limit)
        if course_code:
            q = q.where(func.upper(Submission.course_code) == course_code.strip().upper())
        if start:
            q = q.where(Submission.session_date >= start)
        if end:
            q = q.where(Submission.session_date <= end)
        if saved_by:
            q = q.where(Submission.saved_by == saved_by)
        if academic_year:
            q = q.where(Submission.academic_year == academic_year)
        return [
            {
                "id": sub.id,
                "course_code": sub.course_code,
                "session_type": sub.session_type,
                "session_date": sub.session_date,
                "session_time": sub.session_time,
                "academic_year": sub.academic_year,
                "semester": sub.semester,
                "present": sub.present_count,
                "absent": sub.absent_count,
                "unmatched": sub.unmatched,
                "saved_by": sub.saved_by,
                "saved_at": sub.saved_at,
            }
            for sub in s.scalars(q)
        ]


def submission_marks(submission_id: int) -> list[dict]:
    with session_scope() as s:
        q = select(Mark).where(Mark.submission_id == submission_id).order_by(Mark.reg_no)
        return [{"reg_no": m.reg_no, "status": m.status} for m in s.scalars(q)]


def course_codes() -> list[str]:
    with session_scope() as s:
        return sorted(s.scalars(select(Submission.course_code).distinct()))


def academic_years() -> list[str]:
    with session_scope() as s:
        return sorted((y for y in s.scalars(select(Submission.academic_year).distinct()) if y), reverse=True)
