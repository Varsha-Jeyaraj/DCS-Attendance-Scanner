"""Academic setup: current academic year and semester, courses, staff, and who teaches what."""
from __future__ import annotations

import copy
import functools
import logging
import math
import re
import threading
import time as _time
from datetime import date, time
from typing import Optional

from sqlalchemy import delete, func, select

import audit
import seed_data
from db import Course, CourseLecturer, Setting, Staff, Term, session_scope

log = logging.getLogger(__name__)

STREAMS = ("S", "G", "M", "X")
SEMESTERS = ("1", "2")
_YEAR_RE = re.compile(r"^(20\d{2})/(20\d{2})$")


class SetupError(Exception):
    """A problem to show to the person using the app."""


# ---------------------------------------------------------------- Read cache
# Every widget change on a page reruns it, and the database may be far away, so the
# setup data below (which rarely changes) is kept in memory for a short time.
# Every function here that writes it clears the cache, so changes show at once.

CACHE_SECONDS = 120
_cache: dict = {}
_cache_lock = threading.Lock()


def _cached(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        key = (fn.__name__, args, tuple(sorted(kwargs.items())))
        now = _time.monotonic()
        with _cache_lock:
            hit = _cache.get(key)
        if hit is None or now - hit[0] > CACHE_SECONDS:
            hit = (now, fn(*args, **kwargs))
            with _cache_lock:
                _cache[key] = hit
        return copy.deepcopy(hit[1])  # callers may change what they get back
    return wrapper


def _clears_cache(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        finally:
            clear_cache()
    return wrapper


def clear_cache():
    with _cache_lock:
        _cache.clear()


# ---------------------------------------------------------------- Academic year and semester

def validate_academic_year(value: str) -> str:
    value = (value or "").strip()
    m = _YEAR_RE.match(value)
    if not m or int(m.group(2)) != int(m.group(1)) + 1:
        raise SetupError("Enter the academic year as 20xx/20yy, for example 2025/2026.")
    return value


def next_term(year: str, semester: str) -> tuple[str, str]:
    """The term after this one: semester 1 -> 2, semester 2 -> semester 1 of the next year."""
    if semester == "1":
        return year, "2"
    start = int(year[:4]) + 1
    return f"{start}/{start + 1}", "1"


@_cached
def get_term() -> tuple[str, str]:
    """(academic year, semester) set by an admin; ("", "") if not set yet."""
    with session_scope() as s:
        values = {row.key: row.value for row in s.scalars(select(Setting).where(Setting.key.in_(["academic_year", "semester"])))}
    return values.get("academic_year", ""), values.get("semester", "")


@_clears_cache
def set_term(academic_year: str, semester: str, actor: str):
    academic_year = validate_academic_year(academic_year)
    if semester not in SEMESTERS:
        raise SetupError("Semester must be 1 or 2.")
    with session_scope() as s:
        for key, value in (("academic_year", academic_year), ("semester", semester)):
            _set_setting(s, key, value, actor)
        audit.record(s, actor, "term_changed", f"{academic_year} semester {semester}")


@_cached
def _get_setting(key: str, default: str = "") -> str:
    with session_scope() as s:
        row = s.get(Setting, key)
        return row.value if row else default


def _set_setting(s, key: str, value: str, actor: str):
    row = s.get(Setting, key)
    if row:
        row.value, row.updated_by = value, actor
    else:
        s.add(Setting(key=key, value=value, updated_by=actor))


LEVELS = (1, 2, 3, 4)

# ---------------------------------------------------------------- General settings

DEFAULT_DEPARTMENT = "Computer Science"
DEFAULT_LOW_ATTENDANCE = 80  # percent; at or below this a student is highlighted in the sheets
# How "Ab" cells are marked in the attendance sheets: fill colour, font colour, both, or neither.
ABSENT_STYLES = {"fill": "Highlight the cell", "font": "Change the font colour", "both": "Both", "none": "No colour"}
DEFAULT_ABSENT_STYLE = "fill"
DEFAULT_ABSENT_FILL = "#00FFFF"  # cyan
DEFAULT_ABSENT_FONT = "#C00000"  # dark red
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


@_cached
def get_general_settings() -> dict:
    """Department name, low-attendance threshold (percent) and stream names, as set by an admin."""
    keys = ["department_name", "low_attendance_percent", "absent_style", "absent_fill", "absent_font"] + [
        f"stream_name_{k}" for k in STREAMS]
    with session_scope() as s:
        values = {row.key: row.value for row in s.scalars(select(Setting).where(Setting.key.in_(keys)))}
    try:
        low = int(values.get("low_attendance_percent", DEFAULT_LOW_ATTENDANCE))
    except ValueError:
        low = DEFAULT_LOW_ATTENDANCE
    return {
        "department": values.get("department_name") or DEFAULT_DEPARTMENT,
        "low_attendance": low,
        "stream_names": {k: values.get(f"stream_name_{k}") or seed_data.STREAMS.get(k, k) for k in STREAMS},
        "absent_style": values.get("absent_style") if values.get("absent_style") in ABSENT_STYLES
        else DEFAULT_ABSENT_STYLE,
        "absent_fill": values.get("absent_fill") if _HEX_RE.match(values.get("absent_fill") or "")
        else DEFAULT_ABSENT_FILL,
        "absent_font": values.get("absent_font") if _HEX_RE.match(values.get("absent_font") or "")
        else DEFAULT_ABSENT_FONT,
    }


@_clears_cache
def save_general_settings(department: str, low_attendance: int, stream_names: dict, actor: str,
                          absent_style: str = DEFAULT_ABSENT_STYLE, absent_fill: str = DEFAULT_ABSENT_FILL,
                          absent_font: str = DEFAULT_ABSENT_FONT):
    department = " ".join((department or "").split())
    if not department:
        raise SetupError("Enter the department name.")
    if not 1 <= int(low_attendance) <= 100:
        raise SetupError("The low-attendance threshold must be between 1 and 100 percent.")
    names = {k: " ".join(str(stream_names.get(k, "")).split()) for k in STREAMS}
    if missing := [k for k, v in names.items() if not v]:
        raise SetupError(f"Enter a name for stream {', '.join(missing)}.")
    if absent_style not in ABSENT_STYLES:
        raise SetupError("Choose how absences are marked in the sheets.")
    if not (_HEX_RE.match(absent_fill or "") and _HEX_RE.match(absent_font or "")):
        raise SetupError("Choose the colours for absences.")
    with session_scope() as s:
        _set_setting(s, "absent_style", absent_style, actor)
        _set_setting(s, "absent_fill", absent_fill.upper(), actor)
        _set_setting(s, "absent_font", absent_font.upper(), actor)
        _set_setting(s, "department_name", department, actor)
        _set_setting(s, "low_attendance_percent", str(int(low_attendance)), actor)
        for k, v in names.items():
            _set_setting(s, f"stream_name_{k}", v, actor)
        audit.record(s, actor, "settings_changed", "general",
                     f"{department}; low attendance {int(low_attendance)}%; absences: "
                     f"{ABSENT_STYLES[absent_style].lower()}")
_SHEET_ID_RE = re.compile(r"/d/([a-zA-Z0-9_-]+)")


def clean_sheet_id(ref: str) -> str:
    """The sheet ID from an ID or a full link."""
    ref = (ref or "").strip()
    m = _SHEET_ID_RE.search(ref)
    return m.group(1) if m else ref


@_cached
def get_term_details(academic_year: str, semester: str) -> dict:
    """Dates, timetable sheet and each level's attendance sheet of a term; empty values if not set.

    "attendance_sheets" is {level (1-4): sheet ID or ""}.
    """
    with session_scope() as s:
        t = s.scalar(select(Term).where(Term.academic_year == academic_year, Term.semester == semester))
        if not t:
            return {"start_date": None, "end_date": None, "timetable_sheet": "", "timetable_tabs": "",
                    "attendance_sheets": {level: "" for level in LEVELS}}
        return {"start_date": t.start_date, "end_date": t.end_date,
                "timetable_sheet": t.timetable_sheet, "timetable_tabs": t.timetable_tabs,
                "attendance_sheets": {level: getattr(t, f"attendance_sheet_{level}") or "" for level in LEVELS}}


@_clears_cache
def save_term_details(academic_year: str, semester: str, start_date: Optional[date], end_date: Optional[date],
                      timetable_sheet: str, timetable_tabs: str, attendance_sheets: dict, actor: str):
    """attendance_sheets: {level (1-4): Google Sheet ID or link}; empty for a level with no sheet yet."""
    academic_year = validate_academic_year(academic_year)
    if semester not in SEMESTERS:
        raise SetupError("Semester must be 1 or 2.")
    if start_date and end_date and end_date < start_date:
        raise SetupError("The semester end date is before its start date.")
    sheets = {level: clean_sheet_id(attendance_sheets.get(level, "")) for level in LEVELS}
    with session_scope() as s:
        t = s.scalar(select(Term).where(Term.academic_year == academic_year, Term.semester == semester))
        if not t:
            t = Term(academic_year=academic_year, semester=semester)
            s.add(t)
        t.start_date, t.end_date = start_date, end_date
        t.timetable_sheet, t.timetable_tabs = (timetable_sheet or "").strip(), (timetable_tabs or "").strip()
        for level, sheet in sheets.items():
            setattr(t, f"attendance_sheet_{level}", sheet)
        t.updated_by = actor
        levels_set = ", ".join(str(level) for level, sheet in sheets.items() if sheet) or "none"
        audit.record(s, actor, "term_details_changed", f"{academic_year} semester {semester}",
                     f"starts {start_date or '-'}, ends {end_date or '-'}, timetable {'set' if t.timetable_sheet else 'not set'}, "
                     f"attendance sheets for levels: {levels_set}")


def attendance_sheet_for(level: int, academic_year: str, semester: str) -> str:
    """The attendance Google Sheet ID of a level (1-4) in a term; "" if none is set."""
    return get_term_details(academic_year, semester)["attendance_sheets"].get(int(level), "")


def get_reminder_time() -> time:
    """Time of day when missing attendance is reported (default 5:00 PM)."""
    value = _get_setting("reminder_time", "17:00")
    try:
        hour, minute = (int(x) for x in value.split(":"))
        return time(hour, minute)
    except ValueError:
        return time(17, 0)


@_clears_cache
def set_reminder_time(value: time, actor: str):
    with session_scope() as s:
        _set_setting(s, "reminder_time", value.strftime("%H:%M"), actor)
        audit.record(s, actor, "reminder_time_changed", value.strftime("%H:%M"))


# ---------------------------------------------------------------- First start

@_clears_cache
def seed_if_empty():
    """Load the courses and staff from the department website into an empty database."""
    with session_scope() as s:
        if not s.scalar(select(func.count()).select_from(Course)):
            for code, title, credits in seed_data.COURSES:
                level, stream, _ = seed_data.parse_code(code)
                s.add(Course(code=code, title=title, level=level, stream=stream, credits=credits))
            audit.record(s, "system", "courses_loaded", "", f"{len(seed_data.COURSES)} courses from csc.jfn.ac.lk")
            log.info("Loaded %d courses", len(seed_data.COURSES))
        if not s.scalar(select(func.count()).select_from(Staff)):
            for title, name, designation, category, email in seed_data.STAFF:
                s.add(Staff(title=title, name=name, designation=designation, category=category, email=email,
                            short_code=seed_data.STAFF_CODES.get(name, "")))
            audit.record(s, "system", "staff_loaded", "", f"{len(seed_data.STAFF)} staff from csc.jfn.ac.lk")
            log.info("Loaded %d staff", len(seed_data.STAFF))
        # Databases loaded before staff had timetable initials: fill in the known ones, once.
        if not s.get(Setting, "staff_codes_loaded"):
            for member in s.scalars(select(Staff).where(Staff.short_code == "")):
                member.short_code = seed_data.STAFF_CODES.get(member.name, "")
            _set_setting(s, "staff_codes_loaded", "yes", "system")


# ---------------------------------------------------------------- Courses

def group_label(level: int, stream: str) -> str:
    return f"{level}{stream}"


@_cached
def course_groups() -> list[str]:
    """Level groups that have courses, e.g. ["1G", "1S", "2G", ...], ordered by level then stream."""
    with session_scope() as s:
        pairs = s.execute(select(Course.level, Course.stream).distinct()).all()
    order = {k: i for i, k in enumerate(STREAMS)}
    return [group_label(l, st) for l, st in sorted(pairs, key=lambda p: (p[0], order.get(p[1], 9)))]


@_cached
def list_courses(active_only: bool = False) -> list[dict]:
    with session_scope() as s:
        q = select(Course).order_by(Course.level, Course.stream, Course.code)
        if active_only:
            q = q.where(Course.is_active.is_(True))
        courses = [
            {"id": c.id, "code": c.code, "title": c.title, "level": c.level, "stream": c.stream,
             "credits": c.credits, "is_active": c.is_active}
            for c in s.scalars(q)
        ]
    order = {k: i for i, k in enumerate(STREAMS)}
    return sorted(courses, key=lambda c: (c["level"], order.get(c["stream"], 9), c["code"]))


def _text(value) -> str:
    """A table cell as text; empty cells (None or NaN) become ""."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return str(value).strip()


def _clean_course(row: dict) -> dict:
    code = _text(row.get("code")).upper()
    title = _text(row.get("title"))
    if not code or not title:
        raise SetupError("Every course needs a code and a title.")
    try:
        level = int(row.get("level"))
        credits = int(row.get("credits") or 0)
    except (TypeError, ValueError):
        raise SetupError(f"{code}: level and credits must be numbers.")
    stream = _text(row.get("stream")).upper()
    if level not in (1, 2, 3, 4):
        raise SetupError(f"{code}: level must be 1 to 4.")
    if stream not in STREAMS:
        raise SetupError(f"{code}: stream must be one of {', '.join(STREAMS)}.")
    return {"code": code, "title": title, "level": level, "stream": stream,
            "credits": credits, "is_active": row.get("is_active") is not False}


@_clears_cache
def save_courses(rows: list[dict], deleted_ids: list[int], actor: str) -> str:
    """Apply edits from the courses table. rows without an id are new. Returns a summary."""
    cleaned = [(row.get("id"), _clean_course(row)) for row in rows]
    codes = [c["code"] for _, c in cleaned]
    dupes = sorted({c for c in codes if codes.count(c) > 1})
    if dupes:
        raise SetupError(f"Course code used more than once: {', '.join(dupes)}.")

    added = changed = removed = 0
    with session_scope() as s:
        for course_id in deleted_ids:
            course = s.get(Course, course_id)
            if course:
                audit.record(s, actor, "course_deleted", course.code, course.title)
                s.delete(course)
                removed += 1
        s.flush()
        for course_id, data in cleaned:
            clash = s.scalar(select(Course).where(Course.code == data["code"]))
            if clash and clash.id != course_id:
                raise SetupError(f"{data['code']} already exists.")
            if course_id:
                course = s.get(Course, int(course_id))
                if not course:
                    continue
                diff = {k: v for k, v in data.items() if getattr(course, k) != v}
                if diff:
                    for k, v in diff.items():
                        setattr(course, k, v)
                    audit.record(s, actor, "course_updated", course.code, ", ".join(f"{k}: {v}" for k, v in diff.items()))
                    changed += 1
            else:
                s.add(Course(**data))
                audit.record(s, actor, "course_added", data["code"], data["title"])
                added += 1
    return f"{added} added, {changed} updated, {removed} deleted."


# ---------------------------------------------------------------- Staff

@_cached
def list_staff(active_only: bool = False) -> list[dict]:
    order = {c: i for i, c in enumerate(seed_data.STAFF_CATEGORIES)}
    with session_scope() as s:
        q = select(Staff)
        if active_only:
            q = q.where(Staff.is_active.is_(True))
        staff = [
            {"id": m.id, "title": m.title, "name": m.name, "short_code": m.short_code,
             "designation": m.designation, "category": m.category,
             "email": m.email, "is_active": m.is_active, "display_name": m.display_name}
            for m in s.scalars(q)
        ]
    return sorted(staff, key=lambda m: (order.get(m["category"], 99), m["id"]))


def _clean_staff(row: dict) -> dict:
    name = _text(row.get("name"))
    if not name:
        raise SetupError("Every staff member needs a name.")
    category = _text(row.get("category")) or "Other"
    if category not in seed_data.STAFF_CATEGORIES:
        category = "Other"
    code = _text(row.get("short_code"))
    if code and not re.fullmatch(r"[A-Za-z]{1,8}", code):
        raise SetupError(f"{name}: timetable initials must be letters only, e.g. AR or SSh.")
    return {
        "title": _text(row.get("title")),
        "name": name,
        "short_code": code,
        "designation": _text(row.get("designation")),
        "category": category,
        "email": _text(row.get("email")),
        "is_active": row.get("is_active") is not False,
    }


@_clears_cache
def save_staff(rows: list[dict], deleted_ids: list[int], actor: str) -> str:
    codes = [_clean_staff(r)["short_code"].upper() for r in rows]
    dupes = sorted({c for c in codes if c and codes.count(c) > 1})
    if dupes:
        raise SetupError(f"Timetable initials used for more than one person: {', '.join(dupes)}.")
    added = changed = removed = 0
    with session_scope() as s:
        for staff_id in deleted_ids:
            member = s.get(Staff, staff_id)
            if member:
                audit.record(s, actor, "staff_deleted", member.display_name)
                s.delete(member)
                removed += 1
        for row in rows:
            data = _clean_staff(row)
            if row.get("id"):
                member = s.get(Staff, int(row["id"]))
                if not member:
                    continue
                diff = {k: v for k, v in data.items() if getattr(member, k) != v}
                if diff:
                    for k, v in diff.items():
                        setattr(member, k, v)
                    audit.record(s, actor, "staff_updated", member.display_name, ", ".join(f"{k}: {v}" for k, v in diff.items()))
                    changed += 1
            else:
                member = Staff(**data)
                s.add(member)
                audit.record(s, actor, "staff_added", member.display_name)
                added += 1
    return f"{added} added, {changed} updated, {removed} deleted."


# ---------------------------------------------------------------- Lecturers per course

@_cached
def lecturers_by_course(academic_year: str) -> dict[int, list[dict]]:
    """{course id: [{"id", "name"}...]} for one academic year."""
    result: dict[int, list[dict]] = {}
    with session_scope() as s:
        q = (select(CourseLecturer.course_id, Staff)
             .join(Staff, Staff.id == CourseLecturer.staff_id)
             .where(CourseLecturer.academic_year == academic_year)
             .order_by(Staff.id))
        for course_id, member in s.execute(q):
            result.setdefault(course_id, []).append(
                {"id": member.id, "name": member.display_name, "short_code": member.short_code})
    return result


@_cached
def courses_by_initials(academic_year: str) -> dict[str, set[str]]:
    """{timetable initials (upper case): course codes that person teaches in the year}."""
    result: dict[str, set[str]] = {}
    with session_scope() as s:
        q = (select(Staff.short_code, Course.code)
             .join(CourseLecturer, CourseLecturer.staff_id == Staff.id)
             .join(Course, Course.id == CourseLecturer.course_id)
             .where(CourseLecturer.academic_year == academic_year, Staff.short_code != ""))
        for code, course_code in s.execute(q):
            result.setdefault(code.upper(), set()).add(course_code)
    return result


def staff_initials() -> dict[str, str]:
    """{initials (upper case): display name} for everyone with initials."""
    return {m["short_code"].upper(): m["display_name"] for m in list_staff() if m["short_code"]}


def lecturers_for(course_id: int, academic_year: str) -> list[str]:
    return [m["name"] for m in lecturers_by_course(academic_year).get(course_id, [])]


def lecturer_options(course_id: int, academic_year: str) -> list[dict]:
    """[{"name", "short_code"}] of the course's lecturers in the year."""
    return lecturers_by_course(academic_year).get(course_id, [])


@_clears_cache
def set_course_lecturers(course_id: int, academic_year: str, staff_ids: list[int], actor: str):
    academic_year = validate_academic_year(academic_year)
    with session_scope() as s:
        course = s.get(Course, course_id)
        if not course:
            raise SetupError("Course not found.")
        current = set(s.scalars(select(CourseLecturer.staff_id).where(
            CourseLecturer.course_id == course_id, CourseLecturer.academic_year == academic_year)))
        wanted = set(staff_ids)
        if current == wanted:
            return
        s.execute(delete(CourseLecturer).where(
            CourseLecturer.course_id == course_id,
            CourseLecturer.academic_year == academic_year,
            CourseLecturer.staff_id.in_(current - wanted)))
        for staff_id in wanted - current:
            s.add(CourseLecturer(course_id=course_id, staff_id=staff_id, academic_year=academic_year))
        names = [m.display_name for m in s.scalars(select(Staff).where(Staff.id.in_(wanted)))] if wanted else []
        audit.record(s, actor, "lecturers_assigned", f"{course.code} ({academic_year})", ", ".join(names) or "none")


@_clears_cache
def copy_lecturers(from_year: str, to_year: str, actor: str) -> int:
    """Copy every course's lecturers from one academic year to another (skipping ones already there)."""
    from_year, to_year = validate_academic_year(from_year), validate_academic_year(to_year)
    if from_year == to_year:
        raise SetupError("Choose a different academic year to copy from.")
    with session_scope() as s:
        existing = set(s.execute(select(CourseLecturer.course_id, CourseLecturer.staff_id)
                                 .where(CourseLecturer.academic_year == to_year)).all())
        source = s.execute(select(CourseLecturer.course_id, CourseLecturer.staff_id)
                           .where(CourseLecturer.academic_year == from_year)).all()
        copied = 0
        for course_id, staff_id in source:
            if (course_id, staff_id) not in existing:
                s.add(CourseLecturer(course_id=course_id, staff_id=staff_id, academic_year=to_year))
                copied += 1
        audit.record(s, actor, "lecturers_copied", f"{from_year} -> {to_year}", f"{copied} assignments")
    return copied


@_cached
def assignment_years() -> list[str]:
    with session_scope() as s:
        return sorted(s.scalars(select(CourseLecturer.academic_year).distinct()), reverse=True)


@_cached
def get_course(course_id: int) -> Optional[dict]:
    with session_scope() as s:
        c = s.get(Course, course_id)
        if not c:
            return None
        return {"id": c.id, "code": c.code, "title": c.title, "level": c.level, "stream": c.stream, "credits": c.credits}
