"""Reads the semester timetable from Google Sheets and finds sessions with no attendance saved.

The department's timetable is a grid:
- a header row with the days (Monday ... Friday), each day merged across three columns:
  group | lecturer initials | venue,
- a time column (e.g. "08.00 - 08.55") whose cells are merged down several rows,
- in each row: the group (1S, "1G & 1S", "3S/3M", "2G (P)", "4X (T)"), the lecturer's initials
  (AR, EYAC, SSh, optionally with a note: "STJ (Emer)") and the venue.

A timetable entry is matched to a course through the lecturer's initials (Setup → Staff) and the
courses assigned to that lecturer for the academic year (Setup → Course lecturers): the course of
one of the entry's groups that the lecturer teaches. A note in brackets after the initials picks
between several such courses by title (Emer → Emerging Trends in Computer Science).
A cell that contains a course code (CSC101S3) is used directly.

The same group and lecturer in consecutive slots is one session (a two- or three-hour class), at
the first slot. "(P)" marks a practical and "(T)" theory.

The sheet is edited during the semester, so each new version is stored with the date it was first
seen; every past day is checked against the version that applied on that day.
"""
from __future__ import annotations

import json
import logging
import re
import time as _time
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy import select

from db import SessionExemption, TimetableVersion, session_scope

log = logging.getLogger(__name__)

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_DAY_RE = re.compile(r"^(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?$", re.I)
_AMPM = r"(a\.?m\.?|p\.?m\.?)"
_TIME_LABEL_RE = re.compile(
    rf"^(\d{{1,2}})(?:[.:](\d{{2}}))?\s*{_AMPM}?\s*(?:(?:-|–|—|to)\s*(\d{{1,2}})(?:[.:](\d{{2}}))?\s*{_AMPM}?)?$",
    re.I,
)
_GROUP_RE = re.compile(r"([1-4])\s*([SGMX])\b", re.I)
_GROUP_CELL_RE = re.compile(r"^(?:[1-4]\s*[SGMX]\b|&|/|,|\band\b|\(\s*[TP]\s*\)|\s)+$", re.I)
_KIND_RE = re.compile(r"\(\s*([TP])\s*\)", re.I)
_CODE_RE = re.compile(r"\b([A-Z]{3})\s?(\d{3})\s?([SGMX])\s?(\d{1,2})(?![A-Z0-9])", re.I)
# Slots that are not classes: skipped without a warning, and never reported as missing.
_BREAK_RE = re.compile(r"\b(lunch|break|interval|recess)\b", re.I)  # e.g. "LUNCH BREAK"
_ACTIVITY_RE = re.compile(r"\b(activit(y|ies)|DCS)\b", re.I)  # e.g. "DCS Activities", "1G & 1S · DCS"
_LECTURER_RE = re.compile(r"^([A-Za-z]{1,8})\s*(?:\((.*)\))?\s*$")
_SHEET_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9_-]+)")
_MAX_ROWS_PER_SLOT = 12
_CACHE_SECONDS = 600
_cache: dict = {}


@dataclass(frozen=True)
class Entry:
    """One weekly class in the timetable."""

    day: int  # 0 = Monday
    start: str  # "HH:MM", 24-hour
    groups: tuple[str, ...]  # e.g. ("1G", "1S")
    lecturer: str = ""  # initials as written, e.g. "SSh"
    note: str = ""  # text in brackets after the initials, e.g. "Emer"
    kind: str = "Theory"  # or "Practical"
    codes: tuple[str, ...] = ()  # course codes written in the cell, if any
    tab: str = ""
    hours: int = 1  # consecutive slots the class takes, e.g. 3 for a 9 AM - 12 noon practical

    @property
    def start_time(self) -> time:
        h, m = self.start.split(":")
        return time(int(h), int(m))

    @property
    def is_activity(self) -> bool:
        """A department activities slot (e.g. lecturer "DCS"), not a class; also in copies stored earlier."""
        return bool(_ACTIVITY_RE.search(f"{self.lecturer} {self.note}"))

    @property
    def label(self) -> str:
        """How the entry appears in the timetable, e.g. "1G & 1S · AR"."""
        who = self.lecturer + (f" ({self.note})" if self.note else "")
        what = " & ".join(self.groups) or "/".join(self.codes)
        if self.kind == "Practical":
            what += " (P)"
        return f"{what} · {who}" if who else what


def format_time(t: time) -> str:
    """Same format the scan form uses, e.g. 4:00 PM."""
    return t.strftime("%I:%M %p").lstrip("0")


def sheet_id(ref: str) -> str:
    """The sheet ID from an ID or a full link."""
    ref = (ref or "").strip()
    m = _SHEET_ID_RE.search(ref)
    return m.group(1) if m else ref


# ---------------------------------------------------------------- Parsing

def parse_time_label(text: str) -> Optional[time]:
    m = _TIME_LABEL_RE.match((text or "").strip())
    if not m:
        return None
    hour, minute, ampm, end_hour, _, _ = m.groups()
    if not (minute or ampm or end_hour):
        return None  # a bare number, e.g. a serial number
    hour, minute = int(hour), int(minute or 0)
    if ampm:
        pm = ampm.lower().startswith("p")
        if pm and hour < 12:
            hour += 12
        elif not pm and hour == 12:
            hour = 0
    elif 1 <= hour <= 7:
        hour += 12
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)


def _day_index(text: str) -> Optional[int]:
    m = _DAY_RE.match((text or "").strip())
    return ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].index(m.group(1).lower()) if m else None


def parse_groups(text: str) -> tuple[tuple[str, ...], str]:
    """Groups and kind from a group cell such as "1G & 1S", "3S/3M", "2 S (T)", "4X(P)"."""
    text = (text or "").strip()
    if not text or not _GROUP_CELL_RE.match(text):
        return (), ""
    groups = tuple(dict.fromkeys(f"{lvl}{stream.upper()}" for lvl, stream in _GROUP_RE.findall(text)))
    kind = _KIND_RE.search(text)
    return groups, ("Practical" if kind and kind.group(1).upper() == "P" else "Theory")


def _codes(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(f"{a}{b}{c}{d}".upper() for a, b, c, d in _CODE_RE.findall(text or "")))


def parse_grid(values: list[list[str]], tab: str = "") -> tuple[list[Entry], list[str]]:
    """Entries from one timetable tab, and warnings to show the admin."""
    width = max((len(r) for r in values), default=0)
    grid = [[str(c).strip() for c in r] + [""] * (width - len(r)) for r in values]
    if not grid or not width:
        return [], [f"{tab}: the tab is empty."]

    def days_in_row(r):
        return sum(1 for c in grid[r] if _day_index(c) is not None)

    def days_in_col(c):
        return sum(1 for r in range(len(grid)) if _day_index(grid[r][c]) is not None)

    best_row = max(range(len(grid)), key=days_in_row)
    best_col = max(range(width), key=days_in_col)
    if max(days_in_row(best_row), days_in_col(best_col)) < 2:
        return [], [f"{tab}: no day names (Monday, Tuesday, ...) found, so the tab was skipped."]
    if days_in_col(best_col) > days_in_row(best_row):  # days down the side: turn it round
        grid = [list(col) for col in zip(*grid)]
        header = best_col
    else:
        header = best_row
    width = len(grid[0])

    # Each day's block of columns (a merged day heading covers the columns to its right).
    blocks: list[tuple[int, list[int]]] = []
    current = None
    for c in range(width):
        d = _day_index(grid[header][c])
        if d is not None:
            current = (d, [c])
            blocks.append(current)
        elif grid[header][c]:
            current = None  # another heading, e.g. "Time", ends the day
        elif current is not None:
            current[1].append(c)
    in_block = {c for _, cols in blocks for c in cols}

    # The time column, and each row's time slot (time cells are merged down several rows).
    # The day headings repeated under the grid end it: below them is only the key to the initials
    # ("AR - Prof. A. Ramanan") and links, not classes.
    end = next((r for r in range(header + 1, len(grid)) if days_in_row(r) >= 2), len(grid))
    rows = range(header + 1, end)
    time_col = max((c for c in range(width) if c not in in_block),
                   key=lambda c: sum(1 for r in rows if parse_time_label(grid[r][c])), default=None)
    if time_col is None or not any(parse_time_label(grid[r][time_col]) for r in rows):
        return [], [f"{tab}: no time slots (e.g. 08.00 - 08.55) found, so the tab was skipped."]
    time_of_row: dict[int, time] = {}
    current_t, rows_in_slot = None, 0
    for r in rows:
        label = grid[r][time_col]
        t = parse_time_label(label)
        if t:
            current_t, rows_in_slot = t, 0
        elif label or rows_in_slot >= _MAX_ROWS_PER_SLOT:
            current_t = None  # e.g. "Interval", or past the end of the grid
        rows_in_slot += 1
        if current_t:
            time_of_row[r] = current_t

    slot_times = sorted(set(time_of_row.values()))
    previous_slot = {}
    for i, t in enumerate(slot_times):
        before = slot_times[i - 1] if i else None
        gap = (t.hour * 60 + t.minute) - (before.hour * 60 + before.minute) if before else None
        previous_slot[t] = before if gap and gap <= 120 else None
    next_slot = {before: t for t, before in previous_slot.items() if before}

    found: dict[tuple, Entry] = {}
    warnings: list[str] = []
    for day, cols in blocks:
        seen_at: dict[time, set[tuple]] = {}
        cells: list[tuple[time, Entry, tuple]] = []
        for r in sorted(time_of_row):
            values = [grid[r][c] for c in cols]
            if not any(values):
                continue
            t = time_of_row[r]
            where = f"{tab}: {DAYS[day]} {format_time(t)}"
            if _ACTIVITY_RE.search(" ".join(values[:2])):
                continue  # department activities, not a class
            groups, kind = parse_groups(values[0])
            codes = _codes(" ".join(values))
            if not groups and not codes:
                if values[0] and not _BREAK_RE.search(values[0]):
                    warnings.append(f"{where}: could not read the group '{values[0]}'.")
                continue
            lecturer = note = ""
            if len(values) > 1 and values[1]:
                m = _LECTURER_RE.match(values[1])
                if m:
                    lecturer, note = m.group(1), (m.group(2) or "").strip()
                else:
                    warnings.append(f"{where}: could not read the lecturer '{values[1]}'.")
            if not kind:
                kind = "Practical" if re.search(r"\b(practical|prac|lab)\b", " ".join(values), re.I) else "Theory"
            entry = Entry(day, t.strftime("%H:%M"), groups, lecturer, note, kind, codes, tab)
            key = (entry.groups, entry.lecturer.upper(), entry.codes, entry.kind)
            seen_at.setdefault(t, set()).add(key)
            cells.append((t, entry, key))
        for t, entry, key in cells:
            if key in seen_at.get(previous_slot[t], set()):
                continue  # continues from the slot before
            hours, nxt = 1, next_slot.get(t)
            while nxt and key in seen_at.get(nxt, set()):
                hours, nxt = hours + 1, next_slot.get(nxt)
            found.setdefault((day, entry.start) + key, replace(entry, hours=hours))

    entries = sorted(found.values(), key=lambda e: (e.day, e.start, e.groups, e.lecturer))
    if not entries:
        warnings.append(f"{tab}: no classes found.")
    return entries, list(dict.fromkeys(warnings))


def read_timetable(sheet_ref: str, tabs: str = "", force: bool = False) -> tuple[list[Entry], list[str]]:
    """Entries and warnings from the timetable spreadsheet. Cached for 10 minutes."""
    from sheets_helper import open_google_sheet

    sid = sheet_id(sheet_ref)
    if not sid:
        return [], ["No timetable sheet has been set for this term."]
    key = (sid, tabs)
    cached = _cache.get(key)
    if cached and not force and _time.time() - cached[0] < _CACHE_SECONDS:
        return cached[1]

    wanted = {t.strip().lower() for t in tabs.split(",") if t.strip()} - {"all", "all tabs"}  # the box's hint, typed in
    spreadsheet = open_google_sheet(sid, "The timetable sheet")
    entries, warnings, seen = [], [], set()
    for ws in spreadsheet.worksheets():
        if wanted and ws.title.strip().lower() not in wanted:
            continue
        seen.add(ws.title.strip().lower())
        e, w = parse_grid(ws.get_all_values(), ws.title)
        entries += e
        warnings += w
    warnings += [f"There is no tab named '{t}' in the timetable sheet." for t in sorted(wanted - seen)]
    result = (entries, warnings)
    _cache[key] = (_time.time(), result)
    return result


# ---------------------------------------------------------------- Matching entries to courses

def resolve(entry: Entry, courses: dict[str, dict], by_initials: dict[str, set[str]]) -> tuple[list[str], str]:
    """The course codes an entry can stand for, or ([], reason)."""
    if entry.codes:
        return list(entry.codes), ""
    if not entry.lecturer:
        return [], "no lecturer in the timetable"
    taught = by_initials.get(entry.lecturer.upper())
    if taught is None:
        return [], f"no staff member has the initials {entry.lecturer}, or they teach no course this year"
    candidates = sorted(code for code in taught
                        if code in courses and f"{courses[code]['level']}{courses[code]['stream']}" in entry.groups)
    if not candidates:
        return [], f"{entry.lecturer} is not assigned to a course of {' & '.join(entry.groups)} this year"
    if entry.note and len(candidates) > 1:
        note = entry.note.lower()
        by_note = [c for c in candidates
                   if any(word.lower().startswith(note) for word in courses[c]["title"].split())
                   or note in courses[c]["title"].lower()]
        candidates = by_note or candidates
    return candidates, ""


# ---------------------------------------------------------------- Versions

def _serialize(entries: list[Entry]) -> str:
    return json.dumps([asdict(e) for e in entries], sort_keys=True)


def _deserialize(text: str) -> list[Entry]:
    return [Entry(**{**d, "groups": tuple(d["groups"]), "codes": tuple(d["codes"])}) for d in json.loads(text)]


def record_version(academic_year: str, semester: str, entries: list[Entry], today: date):
    """Store the timetable if it differs from the last version stored for the term."""
    data = _serialize(entries)
    with session_scope() as s:
        last = s.scalar(select(TimetableVersion)
                        .where(TimetableVersion.academic_year == academic_year, TimetableVersion.semester == semester)
                        .order_by(TimetableVersion.effective_from.desc(), TimetableVersion.id.desc()))
        if last and last.entries == data:
            return
        if last and last.effective_from == today:
            last.entries = data  # edited again the same day
        else:
            s.add(TimetableVersion(academic_year=academic_year, semester=semester, effective_from=today, entries=data))
            log.info("New timetable version for %s semester %s from %s", academic_year, semester, today)


def versions(academic_year: str, semester: str) -> list[tuple[date, list[Entry]]]:
    with session_scope() as s:
        rows = s.scalars(select(TimetableVersion)
                         .where(TimetableVersion.academic_year == academic_year, TimetableVersion.semester == semester)
                         .order_by(TimetableVersion.effective_from, TimetableVersion.id)).all()
        return [(v.effective_from, _deserialize(v.entries)) for v in rows]


def _version_for(day: date, all_versions: list[tuple[date, list[Entry]]]) -> list[Entry]:
    """The version that applied on a day; the first version also covers the days before it was read."""
    chosen = all_versions[0][1]
    for effective_from, entries in all_versions:
        if effective_from <= day:
            chosen = entries
    return chosen


# ---------------------------------------------------------------- Missing attendance

def reminder_cutoff(now: datetime, reminder_at: time) -> datetime:
    """The most recent reminder time: today's if it has passed, otherwise yesterday's."""
    today_at = now.replace(hour=reminder_at.hour, minute=reminder_at.minute, second=0, microsecond=0)
    return today_at if now >= today_at else today_at - timedelta(days=1)


def expected_sessions(all_versions, start: date, end: Optional[date], cutoff: datetime,
                      courses: dict[str, dict], by_initials: dict[str, set[str]],
                      include_unresolved: bool = False) -> tuple[list[dict], dict]:
    """Sessions held so far, and {entry: reason} for timetable entries that match no course.

    With include_unresolved, those entries are in the sessions too, with no candidates and the reason.
    """
    sessions, unresolved = [], {}
    last = min(cutoff.date(), end) if end else cutoff.date()
    d = start
    while d <= last:
        for e in _version_for(d, all_versions):
            if e.day != d.weekday() or e.is_activity:
                continue
            if datetime.combine(d, e.start_time, tzinfo=cutoff.tzinfo) > cutoff:
                continue
            candidates, reason = resolve(e, courses, by_initials)
            if not candidates:
                unresolved[f"{DAYS[e.day]} {format_time(e.start_time)} · {e.label}"] = reason
                if not include_unresolved:
                    continue
            sessions.append({"date": d, "time": format_time(e.start_time), "start": e.start_time,
                             "label": e.label, "groups": e.groups, "lecturer": e.lecturer,
                             "kind": e.kind, "hours": e.hours, "candidates": candidates,
                             "codes": e.codes, "unmatched": reason})
        d += timedelta(days=1)
    return sessions, unresolved


def find_missing(expected: list[dict], submissions: list[dict], exemptions: list[dict]) -> list[dict]:
    """Expected sessions with neither saved attendance nor a "not held" mark.

    A session is recorded by attendance saved on the same date for one of its courses: first with
    the same start time, then any left over (staff may type a slightly different time).
    """
    whole_days = {e["session_date"] for e in exemptions if e["course_code"] == "*"}
    exempt = {(e["session_date"], e["course_code"], e["start_time"]) for e in exemptions}

    saved: dict[date, list[list]] = {}
    for sub in submissions:
        saved.setdefault(sub["session_date"], []).append([sub["course_code"].upper(), sub["session_time"], False])

    by_date: dict[date, list[dict]] = {}
    for e in expected:
        if e["date"] in whole_days or (e["date"], e["label"], e["time"]) in exempt:
            continue
        by_date.setdefault(e["date"], []).append(e)

    missing = []
    for day, sessions in by_date.items():
        subs = saved.get(day, [])
        recorded = set()
        for exact in (True, False):
            for i, s in enumerate(sessions):
                if i in recorded:
                    continue
                for sub in subs:
                    if not sub[2] and sub[0] in s["candidates"] and (not exact or sub[1] == s["time"]):
                        # A shared session (3S & 3M) is saved once per course: use up all of them.
                        for other in subs:
                            if other[1] == sub[1] and other[0] in s["candidates"]:
                                other[2] = True
                        recorded.add(i)
                        break
        missing += [s for i, s in enumerate(sessions) if i not in recorded]
    return sorted(missing, key=lambda m: (m["date"], m["start"], m["label"]))


# ---------------------------------------------------------------- "Not held" marks

def list_exemptions(start: Optional[date] = None) -> list[dict]:
    with session_scope() as s:
        q = select(SessionExemption).order_by(SessionExemption.session_date.desc())
        if start:
            q = q.where(SessionExemption.session_date >= start)
        return [{"id": e.id, "session_date": e.session_date, "course_code": e.course_code,
                 "start_time": e.start_time, "reason": e.reason, "created_by": e.created_by}
                for e in s.scalars(q)]


def add_exemptions(items: list[tuple[date, str, str]], reason: str, actor: str):
    """items: (date, entry label or "*", start time or "")."""
    import audit

    with session_scope() as s:
        for session_date, label, start in items:
            exists = s.scalar(select(SessionExemption).where(
                SessionExemption.session_date == session_date,
                SessionExemption.course_code == label,
                SessionExemption.start_time == start))
            if exists:
                continue
            s.add(SessionExemption(session_date=session_date, course_code=label, start_time=start,
                                   reason=reason, created_by=actor))
            what = "all classes" if label == "*" else f"{label} {start}".strip()
            audit.record(s, actor, "session_not_held", what, f"{session_date:%d/%m/%Y}: {reason}")


def remove_exemption(exemption_id: int, actor: str):
    import audit

    with session_scope() as s:
        e = s.get(SessionExemption, exemption_id)
        if e:
            audit.record(s, actor, "session_not_held_removed", e.course_code, f"{e.session_date:%d/%m/%Y}")
            s.delete(e)


# ---------------------------------------------------------------- Reading the current term's timetable

def _term_versions(year: str, semester: str, details: dict, force: bool = False) -> tuple[list, list[str], bool]:
    """Every stored timetable version of the term, after storing the sheet as it is now if it changed.

    Returns (versions, warnings, read_ok): the notes from reading the sheet, or why it could not be read.
    """
    from config import local_timezone
    from sheets_helper import SheetError

    try:
        entries, warnings = read_timetable(details["timetable_sheet"], details["timetable_tabs"], force)
        if entries:
            record_version(year, semester, entries, datetime.now(local_timezone()).date())
    except SheetError as e:  # a setup problem with a clear fix: no traceback needed
        log.warning("Could not read the timetable: %s", e)
        warnings = [f"{e} Until then, the last copy read is used."]
    except Exception as e:
        log.exception("Could not read the timetable")
        warnings = [f"Could not read the timetable sheet just now ({e}); using the last copy read."]
    else:
        return versions(year, semester), warnings, True
    return versions(year, semester), warnings, False


def sessions_on(day: date) -> dict:
    """The current term's timetabled sessions on one day, each with whether its attendance is saved.

    status is "ok", or one of "no_term", "no_timetable", "error" with a message.
    Each session has status "saved", "not_held" (with "reason") or "pending".
    """
    import academics
    import audit
    from config import local_timezone

    year, semester = academics.get_term()
    result = {"status": "ok", "message": "", "academic_year": year, "semester": semester, "sessions": [],
              "warnings": [], "holiday": ""}
    if not year:
        return result | {"status": "no_term", "message": "The current academic year and semester are not set."}
    details = academics.get_term_details(year, semester)
    if not details["timetable_sheet"]:
        return result | {"status": "no_timetable",
                         "message": f"No timetable sheet is set for {year} Semester {semester}."}

    all_versions, warnings, read_ok = _term_versions(year, semester, details)
    if not all_versions:
        # Say why, e.g. "There is no tab named ..." when the tabs to read are mistyped.
        why = [w for w in warnings if "no tab named" in w or "could not" in w.lower()] or warnings
        return result | {"status": "error", "message": " ".join(why[:3]) or "The timetable has no classes.",
                         "fixable": read_ok}
    if read_ok:
        warnings = []  # notes about the whole sheet belong on the Setup and Missing pages

    courses = {c["code"]: c for c in academics.list_courses()}
    by_initials = academics.courses_by_initials(year)
    end_of_day = datetime.combine(day, time.max, tzinfo=local_timezone())
    expected, unresolved = expected_sessions(all_versions, day, day, end_of_day, courses, by_initials,
                                             include_unresolved=True)
    exemptions = [e for e in list_exemptions(day) if e["session_date"] == day]
    submissions = audit.list_submissions(start=day, end=day, limit=10_000)
    matched = [s for s in expected if s["candidates"]]
    pending = {id(m) for m in find_missing(matched, submissions, exemptions)}
    # An entry with no course is saved once attendance is saved at its time for a course of its groups.
    saved_at = {(sub["course_code"].upper(), sub["session_time"]) for sub in submissions}
    for s in expected:
        if not s["candidates"]:
            group_codes = {c for c, info in courses.items() if f"{info['level']}{info['stream']}" in s["groups"]}
            if not any((c, s["time"]) in saved_at for c in group_codes | set(s["codes"])):
                pending.add(id(s))

    holiday = next((e["reason"] for e in exemptions if e["course_code"] == "*"), "")
    not_held = {(e["course_code"], e["start_time"]): e["reason"] for e in exemptions}
    initials = academics.staff_initials()
    for s in expected:
        reason = holiday or not_held.get((s["label"], s["time"]))
        s["status"] = "not_held" if reason else "pending" if id(s) in pending else "saved"
        s["reason"] = reason or ""
        groups_of = [f"{courses[c]['level']}{courses[c]['stream']}" for c in s["candidates"] if c in courses]
        joint = len(groups_of) > 1 and len(set(groups_of)) == len(groups_of)  # one course per group
        s["courses"] = ((" & " if joint else " / ").join(s["candidates"]) or " & ".join(s["groups"])
                        or "/".join(s["codes"]))
        s["titles"] = " / ".join(dict.fromkeys(courses[c]["title"] for c in s["candidates"] if c in courses))
        s["lecturer_name"] = initials.get(s["lecturer"].upper(), s["lecturer"])
    expected.sort(key=lambda s: (s["start"], s["label"]))
    return result | {"sessions": expected, "warnings": warnings, "holiday": holiday}


# ---------------------------------------------------------------- Report for the current term

def missing_report(force: bool = False) -> dict:
    """Missing attendance for the current term, up to the most recent reminder time.

    status is "ok", or one of "no_term", "no_start", "no_timetable", "error" with a message.
    """
    import academics
    import audit
    from config import local_timezone

    year, semester = academics.get_term()
    report = {"status": "ok", "message": "", "academic_year": year, "semester": semester, "missing": [],
              "expected_count": 0, "warnings": [], "unresolved": {}, "cutoff": None, "start_date": None}
    if not year:
        return report | {"status": "no_term", "message": "The current academic year and semester are not set."}
    details = academics.get_term_details(year, semester)
    if not details["start_date"]:
        return report | {"status": "no_start", "message": f"No start date is set for {year} Semester {semester}."}
    if not details["timetable_sheet"]:
        return report | {"status": "no_timetable", "message": f"No timetable sheet is set for {year} Semester {semester}."}

    now = datetime.now(local_timezone())
    all_versions, warnings, _ = _term_versions(year, semester, details, force)
    if not all_versions:
        return report | {"status": "error", "message": warnings[0] if warnings else "The timetable has no classes."}

    courses = {c["code"]: c for c in academics.list_courses()}
    by_initials = academics.courses_by_initials(year)
    start, end = details["start_date"], details["end_date"]
    cutoff = reminder_cutoff(now, academics.get_reminder_time())
    expected, unresolved = expected_sessions(all_versions, start, end, cutoff, courses, by_initials)
    submissions = audit.list_submissions(start=start, end=cutoff.date(), limit=100_000)
    missing = find_missing(expected, submissions, list_exemptions(start))

    initials = academics.staff_initials()
    for m in missing:
        m["courses"] = " / ".join(m["candidates"])
        m["titles"] = " / ".join(dict.fromkeys(courses[c]["title"] for c in m["candidates"] if c in courses))
        m["lecturer_name"] = initials.get(m["lecturer"].upper(), m["lecturer"])
    return report | {"missing": missing, "expected_count": len(expected), "warnings": warnings,
                     "unresolved": unresolved, "cutoff": cutoff, "start_date": start}
