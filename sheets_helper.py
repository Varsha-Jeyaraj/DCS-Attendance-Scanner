"""Writes attendance into each level's attendance Google Sheet.

Every academic year and semester, each level (1-4) has its own attendance spreadsheet,
set by an admin on Setup -> Academic term. Both streams of a level (e.g. 2G and 2S) use
it. The layout follows the department's workbook:

Course tab, named by course code ("CSC203S2", "CSC202S2 (P)", "CSC211S2 (I & II)"):
    Row 1   A "Course:   CSC203S2 - Operating Systems"  F "Total hours taken"  G "Total No. of students"
    Row 2   A "Semester: Semester II"   F total hours   G number of students   H.. Theory / Practical
    Row 3   A "Academic Year : 2023/2024"                                   H.. lecturer initials
    Row 4   S. No. | Reg. No. | Attended hours | % | Present | Excuse | Absent | H.. date
    Row 5                       P & E               P         E        Ab      H.. day (=H4)
    Row 6                                                                      H.. time
    Row 7+  one row per student; H.. P, E or Ab
  Each column is one hour, so a three-hour practical takes three columns.

Summary tab per level and stream ("2S _Summary"): each student's attendance % in each course.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, datetime, time, timedelta

import gspread
import streamlit as st
from google.oauth2.service_account import Credentials
from gspread.utils import ValueInputOption, ValueRenderOption, rowcol_to_a1

from config import get_secret, get_service_account_info

log = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

# Course tab layout (1-based rows and columns).
ROW_TYPE, ROW_LECTURER, ROW_DATE, ROW_DAY, ROW_TIME = 2, 3, 4, 5, 6
FIRST_STUDENT_ROW = 7
FIRST_SESSION_COL = 8  # H

# Summary tab layout.
SUMMARY_HEADER_ROW = 6
SUMMARY_FIRST_COURSE_COL = 5  # E

_EPOCH = date(1899, 12, 30)  # day 0 of spreadsheet dates
_ROMAN = {"1": "I", "2": "II"}

DATE_FORMAT = 'd"/"m"/"yyyy'
DAY_FORMAT = "ddd"
TIME_FORMAT = "h:mm AM/PM"
LOW_ATTENDANCE = 0.8  # default; the app passes the threshold set in Setup


class SheetError(Exception):
    """A problem to show to the person using the app."""


# ---------------------------------------------------------------- Connection

@st.cache_resource
def get_google_client():
    """The gspread client, from [gcp_service_account] in secrets or a local service_account.json."""
    info = get_service_account_info()
    if info:
        creds = Credentials.from_service_account_info(info, scopes=SCOPES)
    else:
        creds_file = str(get_secret("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json"))
        if not os.path.exists(creds_file):
            raise SheetError(
                f"Google credentials not found: no [gcp_service_account] secret and no file '{creds_file}'."
            )
        creds = Credentials.from_service_account_file(creds_file, scopes=SCOPES)
    return gspread.authorize(creds)


def service_account_email() -> str:
    """The address a Google Sheet must be shared with so the app can open it."""
    info = get_service_account_info()
    if not info:
        path = str(get_secret("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json"))
        try:
            with open(path, encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            return ""
    return str(info.get("client_email", ""))


def get_spreadsheet():
    """The sheet in GOOGLE_SHEET_ID. Only used to import accounts from older versions (manage.py)."""
    sheet_id = get_secret("GOOGLE_SHEET_ID")
    if not sheet_id:
        raise SheetError("GOOGLE_SHEET_ID is not set.")
    return get_google_client().open_by_key(sheet_id)


OFFICE_FILE_HELP = (
    "is an Excel file stored in Google Drive, not a Google Sheet, so the app cannot open it. "
    "Open it in Google Drive, choose File → Save as Google Sheets, and use the new sheet's link "
    "(the new copy must also be shared with the app's service account)."
)


def is_office_file_error(e: Exception) -> bool:
    return isinstance(e, gspread.exceptions.APIError) and "must not be an office file" in str(e).lower()


def open_google_sheet(sheet_id: str, what: str = "This sheet"):
    """Open a Google Sheet by ID; raise SheetError with a clear fix if it is an uploaded Excel file."""
    try:
        return get_google_client().open_by_key(sheet_id)
    except gspread.exceptions.APIError as e:
        if is_office_file_error(e):
            raise SheetError(f"{what} {OFFICE_FILE_HELP}") from e
        raise


def open_attendance_sheet(sheet_id: str, levels: str = ""):
    what = f"The attendance sheet{' for ' + levels if levels else ''}"
    try:
        return open_google_sheet(sheet_id, what)
    except SheetError:
        raise
    except (gspread.exceptions.SpreadsheetNotFound, gspread.exceptions.APIError) as e:
        log.warning("Cannot open attendance sheet %s: %s", sheet_id, e)
        raise SheetError(
            f"Could not open the attendance sheet{' for ' + levels if levels else ''}. Check its ID on "
            f"Setup → Academic term, and that it is shared with {service_account_email() or 'the app’s service account'} as Editor."
        ) from e


def describe_sheet(sheet_id: str) -> dict:
    """{"title", "tabs"} of an attendance spreadsheet, for checking the setup."""
    spreadsheet = open_attendance_sheet(sheet_id)
    return {"title": spreadsheet.title, "tabs": [ws.title for ws in spreadsheet.worksheets()]}


# ---------------------------------------------------------------- Finding tabs

def find_course_tab(titles: list[str], course_code: str, session_type: str = "") -> str | None:
    """The tab for a course: its code, optionally followed by a note such as "(P)" or "(I & II)".

    If a course has a practical tab and another tab, practicals go to the "(P)" tab.
    """
    pattern = re.compile(rf"^{re.escape(course_code.strip().lower())}(?:\s|\(|$)")
    matches = [t for t in titles if pattern.match(t.strip().lower())]
    if len(matches) <= 1:
        return matches[0] if matches else None
    practical = [t for t in matches if "(p)" in t.lower()]
    other = [t for t in matches if t not in practical]
    preferred = practical if session_type == "Practical" else other
    exact = [t for t in preferred if t.strip().lower() == course_code.strip().lower()]
    return (exact or preferred or matches)[0]


def _is_summary_title(title: str, group: str) -> bool:
    return re.sub(r"[\s_\-]", "", title.lower()) == f"{group.lower()}summary"


def find_summary_tab(titles: list[str], group: str) -> str | None:
    return next((t for t in titles if _is_summary_title(t, group)), None)


# ---------------------------------------------------------------- Values

def _date_serial(d: date) -> int:
    return (d - _EPOCH).days


def _time_serial(hour: int, minute: int) -> float:
    return (hour * 60 + minute) / 1440


def _as_date(value) -> date | None:
    if isinstance(value, (int, float)) and value > 1:
        return _EPOCH + timedelta(days=int(value))
    text = str(value or "").strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _as_time(value) -> tuple[int, int] | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minutes = round((value % 1) * 1440)
        return divmod(minutes, 60) if value % 1 else None
    text = str(value or "").replace(" ", " ").replace(".", ":").strip().upper()
    for fmt in ("%I:%M %p", "%I:%M%p", "%H:%M", "%I %p", "%I%p"):
        try:
            t = datetime.strptime(text, fmt)
            return t.hour, t.minute
        except ValueError:
            continue
    return None


def _cell(rows: list[list], row: int, col: int):
    """Value at 1-based (row, col) of a block read from row 1."""
    if row - 1 < len(rows) and col - 1 < len(rows[row - 1]):
        return rows[row - 1][col - 1]
    return ""


def _col_letter(col: int) -> str:
    return rowcol_to_a1(1, col)[:-1]


def _quote(title: str) -> str:
    return "'" + title.replace("'", "''") + "'"


def _grid(ws, r1: int, c1: int, r2: int | None = None, c2: int | None = None) -> dict:
    """GridRange from 1-based inclusive rows/columns; None leaves the end open."""
    g = {"sheetId": ws.id, "startRowIndex": r1 - 1, "startColumnIndex": c1 - 1}
    if r2 is not None:
        g["endRowIndex"] = r2
    if c2 is not None:
        g["endColumnIndex"] = c2
    return g


def _repeat(ws, r1, c1, r2, c2, fmt: dict) -> dict:
    fields = ",".join(f"userEnteredFormat.{k}" for k in fmt)
    return {"repeatCell": {"range": _grid(ws, r1, c1, r2, c2), "cell": {"userEnteredFormat": fmt}, "fields": fields}}


def _number_format(pattern: str, kind: str = "NUMBER") -> dict:
    return {"numberFormat": {"type": kind, "pattern": pattern}}


def _low_attendance_rule(ws, r1: int, col: int, inclusive: bool, threshold: float = LOW_ATTENDANCE) -> dict:
    """Highlight percentages below (or at) threshold (0-1) in one column from row r1 down."""
    cell = f"{_col_letter(col)}{r1}"
    formula = f"=AND(ISNUMBER({cell}),{cell}{'<=' if inclusive else '<'}{threshold:g})"
    return {"addConditionalFormatRule": {"index": 0, "rule": {
        "ranges": [_grid(ws, r1, col, None, col)],
        "booleanRule": {
            "condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": formula}]},
            "format": {"backgroundColor": {"red": 0.957, "green": 0.78, "blue": 0.765}},
        },
    }}}


def _rgb(hex_colour: str) -> dict:
    h = hex_colour.lstrip("#")
    return {k: int(h[i:i + 2], 16) / 255 for k, i in (("red", 0), ("green", 2), ("blue", 4))}


def _status_colours(ws, records: dict, row_of: dict, cols: list[int], absent_format: dict | None) -> list[dict]:
    """Requests that colour "Ab" cells as set in Setup, and clear the colour of the others.

    Clearing matters when a session is saved again and a student's status changed.
    """
    fmt = absent_format or {"style": "fill", "fill": "#00FFFF", "font": "#C00000"}
    style = fmt.get("style", "fill")
    absent = {}
    if style in ("fill", "both"):
        absent["backgroundColor"] = _rgb(fmt["fill"])
    if style in ("font", "both"):
        absent["textFormat"] = {"foregroundColor": _rgb(fmt["font"])}
    fields = "userEnteredFormat.backgroundColor,userEnteredFormat.textFormat.foregroundColor"
    requests = []
    for reg_no, status in records.items():
        row = row_of.get(str(reg_no).strip().upper())
        if row is None:
            continue
        cell = {"userEnteredFormat": absent if status == "Ab" else {}}
        for col in cols:
            requests.append({"repeatCell": {"range": _grid(ws, row, col, row, col), "cell": cell, "fields": fields}})
    return requests


# ---------------------------------------------------------------- Creating tabs

def _semester_label(semester: str) -> str:
    return _ROMAN.get(semester, semester)


def _student_rows(regs: list[str], first_row: int = FIRST_STUDENT_ROW) -> list[list]:
    rows = []
    for i, reg in enumerate(regs):
        r = first_row + i
        blank = f'IF(ISBLANK(B{r}),""'
        rows.append([
            i + 1, reg,
            f'={blank},COUNTIF(H{r}:{r},"P")+COUNTIF(H{r}:{r},"E"))',
            f'={blank},IF($F$2=0,"",C{r}/$F$2))',
            f'={blank},COUNTIF(H{r}:{r},"P"))',
            f'={blank},COUNTIF(H{r}:{r},"E"))',
            f'={blank},COUNTIF(H{r}:{r},"Ab"))',
        ])
    return rows


def _create_course_tab(spreadsheet, course_code: str, course_title: str, academic_year: str, semester: str,
                       regs: list[str], threshold: float = LOW_ATTENDANCE):
    """A new course tab in the department's layout, with the students from the scan."""
    log.info("%s: creating the course tab with %d students", course_code, len(regs))
    ws = spreadsheet.add_worksheet(title=course_code, rows=max(FIRST_STUDENT_ROW + len(regs) + 30, 100), cols=60)
    last = FIRST_STUDENT_ROW + len(regs) - 1
    ws.batch_update([
        {"range": "A1", "values": [[f"Course:   {course_code}" + (f" - {course_title}" if course_title else "")]]},
        {"range": "F1:H1", "values": [["Total hours taken", "Total No. of students",
                                       "Note: Each time slot represents one hour duration of lecture / practical"]]},
        {"range": "A2", "values": [[f"Semester: Semester {_semester_label(semester)}"]]},
        {"range": "F2:G2", "values": [[f'=COUNTA($H${ROW_DATE}:${ROW_DATE})-COUNTIF($H${ROW_TYPE}:${ROW_TYPE},"R")',
                                       f"=COUNTA(B{FIRST_STUDENT_ROW}:B)"]]},
        {"range": "A3", "values": [[f"Academic Year : {academic_year}"]]},
        {"range": "A4:G4", "values": [["S. No.", "Reg. No.", "Attended hours", "%", "Present", "Excuse", "Absent"]]},
        {"range": "C5:G5", "values": [["P & E", "", "P", "E", "Ab"]]},
        {"range": f"A{FIRST_STUDENT_ROW}:G{last}", "values": _student_rows(regs)},
    ], value_input_option=ValueInputOption.user_entered)

    bold_center = {"textFormat": {"bold": True}, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE"}
    merges = ["A1:E1", "A2:D2", "A3:D3", "A4:A6", "B4:B6", "C5:C6", "D4:D6", "E5:E6", "F5:F6", "G5:G6"]
    requests = [
        {"mergeCells": {"range": gspread.utils.a1_range_to_grid_range(m, ws.id), "mergeType": "MERGE_ALL"}}
        for m in merges
    ] + [
        _repeat(ws, 1, 1, 3, 5, {"textFormat": {"bold": True}, "horizontalAlignment": "LEFT"}),
        _repeat(ws, 1, 6, 2, 7, {**bold_center, "wrapStrategy": "WRAP"}),
        _repeat(ws, ROW_TYPE, FIRST_SESSION_COL, ROW_DATE, None, bold_center),
        _repeat(ws, ROW_DATE, 1, ROW_TIME, 7, {**bold_center, "wrapStrategy": "WRAP"}),
        _repeat(ws, ROW_DATE, FIRST_SESSION_COL, ROW_DATE, None, _number_format(DATE_FORMAT, "DATE")),
        _repeat(ws, ROW_DAY, FIRST_SESSION_COL, ROW_DAY, None,
                {**_number_format(DAY_FORMAT, "DATE"), "horizontalAlignment": "CENTER"}),
        _repeat(ws, ROW_TIME, FIRST_SESSION_COL, ROW_TIME, None,
                {**_number_format(TIME_FORMAT, "TIME"), "horizontalAlignment": "CENTER"}),
        _repeat(ws, FIRST_STUDENT_ROW, 1, None, 1, {"horizontalAlignment": "CENTER"}),
        _repeat(ws, FIRST_STUDENT_ROW, 3, None, None, {"horizontalAlignment": "CENTER"}),
        _repeat(ws, FIRST_STUDENT_ROW, 4, None, 4,
                {**_number_format("0.00%", "PERCENT"), "horizontalAlignment": "CENTER"}),
        {"updateSheetProperties": {"properties": {"sheetId": ws.id, "gridProperties": {
            "frozenRowCount": FIRST_STUDENT_ROW - 1, "frozenColumnCount": FIRST_SESSION_COL - 1}},
            "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount"}},
        _low_attendance_rule(ws, FIRST_STUDENT_ROW, 4, inclusive=True, threshold=threshold),
    ]
    spreadsheet.batch_update({"requests": requests})
    return ws


def _ensure_summary_column(spreadsheet, titles: list[str], group: str, course_tab: str,
                           academic_year: str, semester: str, regs: list[str],
                           department: str = "Computer Science", threshold: float = LOW_ATTENDANCE):
    """Add the course to the level's summary tab ("2S _Summary"), creating the tab if needed."""
    title = find_summary_tab(titles, group)
    if title:
        ws = spreadsheet.worksheet(title)
    else:
        log.info("Creating summary tab for %s", group)
        title = f"{group} _Summary"
        ws = spreadsheet.add_worksheet(title=title, rows=max(SUMMARY_HEADER_ROW + len(regs) + 30, 100), cols=26)
        ws.batch_update([
            {"range": "A1:A4", "values": [[f"Department :  {department}"], [f"Academic Year : {academic_year}"],
                                          [f"Level: {group}"], [f"Semester: {_semester_label(semester)}"]]},
            {"range": f"A{SUMMARY_HEADER_ROW}:D{SUMMARY_HEADER_ROW}",
             "values": [["No.", "Reg.No", "Index No", "Name of the Student"]]},
            {"range": f"A{SUMMARY_HEADER_ROW + 1}:B{SUMMARY_HEADER_ROW + len(regs)}",
             "values": [[i, reg] for i, reg in enumerate(regs, start=1)]},
        ], value_input_option=ValueInputOption.user_entered)
        spreadsheet.batch_update({"requests": [
            {"mergeCells": {"range": gspread.utils.a1_range_to_grid_range(f"A{r}:D{r}", ws.id), "mergeType": "MERGE_ALL"}}
            for r in range(1, 5)
        ] + [
            _repeat(ws, 1, 1, 4, 4, {"textFormat": {"bold": True}}),
            _repeat(ws, SUMMARY_HEADER_ROW, 1, SUMMARY_HEADER_ROW, None,
                    {"textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}),
            {"updateSheetProperties": {"properties": {"sheetId": ws.id, "gridProperties": {
                "frozenRowCount": SUMMARY_HEADER_ROW}}, "fields": "gridProperties.frozenRowCount"}},
        ]})

    header = [str(v).strip() for v in ws.row_values(SUMMARY_HEADER_ROW)]
    if course_tab.strip() in header:
        return
    col = max(len(header) + 1, SUMMARY_FIRST_COURSE_COL)
    if col > ws.col_count:
        ws.add_cols(col - ws.col_count + 5)
    reg_col = ws.col_values(2)
    tab = _quote(course_tab)
    values = [[course_tab]]
    for r in range(SUMMARY_HEADER_ROW + 1, len(reg_col) + 1):
        values.append([f'=IFERROR(INDEX({tab}!$D:$D,MATCH($B{r},{tab}!$B:$B,0)),"")' if reg_col[r - 1].strip() else ""])
    letter = _col_letter(col)
    ws.update(range_name=f"{letter}{SUMMARY_HEADER_ROW}:{letter}{SUMMARY_HEADER_ROW + len(values) - 1}",
              values=values, value_input_option=ValueInputOption.user_entered)
    spreadsheet.batch_update({"requests": [
        _repeat(ws, SUMMARY_HEADER_ROW, col, SUMMARY_HEADER_ROW, col,
                {"textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}),
        _repeat(ws, SUMMARY_HEADER_ROW + 1, col, None, col,
                {**_number_format("0%", "PERCENT"), "horizontalAlignment": "CENTER"}),
        _low_attendance_rule(ws, SUMMARY_HEADER_ROW + 1, col, inclusive=False, threshold=threshold),
    ]})
    log.info("%s: added %s to the summary", title, course_tab)


# ---------------------------------------------------------------- Writing attendance

def session_slots(session_date: date, start: time, hours: int) -> list[tuple[date, tuple[int, int]]]:
    """One (date, (hour, minute)) per hour of the session."""
    return [(session_date, (start.hour + i, start.minute)) for i in range(max(1, hours)) if start.hour + i < 24]


def update_attendance(
    *,
    sheet_id: str,
    group: str,
    course_code: str,
    course_title: str,
    academic_year: str,
    semester: str,
    session_type: str,
    lecturer: str,
    session_date: date,
    start_time: time,
    hours: int,
    attendance_records: dict,
    department: str = "Computer Science",
    low_attendance: float = LOW_ATTENDANCE,
    absent_format: dict | None = None,
    create_tab: bool = True,
) -> dict:
    """Write one session's attendance into the course tab of the level's attendance sheet.

    Finds the columns for the session's hours (date in row 4, time in row 6) or adds them
    in date order, then writes each student's status in the row with their registration number.
    Creates the course tab, and the level's summary tab, if they don't exist.
    department is written in new summary tabs; low_attendance (0-1) is the highlight threshold in new tabs.
    absent_format {"style": fill|font|both|none, "fill": "#RRGGBB", "font": "#RRGGBB"} colours the "Ab" cells.
    create_tab False refuses to create a missing course tab (for a session shared by several courses, where
    the students on the sheet are not all the course's).
    Returns {"matched", "unmatched", "tab", "created"}; raises SheetError if nothing could be written.
    """
    spreadsheet = open_attendance_sheet(sheet_id, f"Level {group[:1]}")
    titles = [ws.title for ws in spreadsheet.worksheets()]
    tab = find_course_tab(titles, course_code, session_type)
    created = tab is None
    if created and not create_tab:
        raise SheetError(
            f"The Level {group[:1]} attendance sheet has no '{course_code}' tab. This session is shared with "
            "other courses, so the app can't tell which students on the sheet are this course's. Add the tab "
            "with its students (registration numbers in column B from row 7), then scan again.")
    if created:
        ws = _create_course_tab(spreadsheet, course_code, course_title, academic_year, semester,
                                sorted(attendance_records), threshold=low_attendance)
        tab = ws.title
    else:
        ws = spreadsheet.worksheet(tab)

    # 1. Students (registration numbers in column B from row 7).
    reg_col = [str(v).strip() for v in ws.col_values(2)]
    row_of = {}
    for i, reg in enumerate(reg_col, start=1):
        if i >= FIRST_STUDENT_ROW and reg:
            row_of.setdefault(reg.upper(), i)
    matched = [str(r).strip() for r in attendance_records if str(r).strip().upper() in row_of]
    unmatched = [str(r).strip() for r in attendance_records if str(r).strip().upper() not in row_of]
    if not matched:
        raise SheetError(
            f"None of the registration numbers were found in column B of the '{tab}' tab. Nothing was saved."
        )

    # 2. Session columns: one per hour.
    head = ws.get(f"A1:{_col_letter(ws.col_count)}{ROW_TIME}", value_render_option=ValueRenderOption.unformatted)
    existing: dict = {}  # (date, (h, m)) -> column
    used: list[tuple] = []  # (date, (h, m) or None, column) for columns with a date
    for col in range(FIRST_SESSION_COL, ws.col_count + 1):
        raw_date = _cell(head, ROW_DATE, col)
        if raw_date in ("", None):
            continue
        d, t = _as_date(raw_date), _as_time(_cell(head, ROW_TIME, col))
        used.append((d, t, col))
        if d and t:
            existing.setdefault((d, t), col)
    last_used = max((c for _, _, c in used), default=FIRST_SESSION_COL - 1)

    slots = session_slots(session_date, start_time, hours)
    new = [s for s in slots if s not in existing]
    if new:
        first = new[0]
        later = [c for d, t, c in used if d and (d, t or (0, 0)) > first]
        n = len(new)
        if later:
            # Keep the columns in date order: insert before the first later session.
            at = min(later)
            spreadsheet.batch_update({"requests": [{"insertDimension": {
                "range": {"sheetId": ws.id, "dimension": "COLUMNS", "startIndex": at - 1, "endIndex": at - 1 + n},
                "inheritFromBefore": at > FIRST_SESSION_COL,
            }}]})
            existing = {k: (c + n if c >= at else c) for k, c in existing.items()}
        else:
            at = last_used + 1
            if at + n - 1 > ws.col_count:
                ws.add_cols(at + n - 1 - ws.col_count + 10)
        log.info("%s: adding %d hour(s) of %s %s at column %d", tab, n, session_type, session_date, at)
        header_values = []
        for i, (d, (h, m)) in enumerate(new):
            col = at + i
            existing[(d, (h, m))] = col
            header_values.append([session_type, lecturer, _date_serial(d), f"={_col_letter(col)}{ROW_DATE}",
                                  _time_serial(h, m)])
        first_letter, last_letter = _col_letter(at), _col_letter(at + n - 1)
        ws.update(range_name=f"{first_letter}{ROW_TYPE}:{last_letter}{ROW_TIME}",
                  values=[list(r) for r in zip(*header_values)],
                  value_input_option=ValueInputOption.user_entered)
        bold_center = {"textFormat": {"bold": True}, "horizontalAlignment": "CENTER"}
        spreadsheet.batch_update({"requests": [
            _repeat(ws, ROW_TYPE, at, ROW_LECTURER, at + n - 1, bold_center),
            _repeat(ws, ROW_DATE, at, ROW_DATE, at + n - 1, {**bold_center, **_number_format(DATE_FORMAT, "DATE")}),
            _repeat(ws, ROW_DAY, at, ROW_DAY, at + n - 1,
                    {"horizontalAlignment": "CENTER", **_number_format(DAY_FORMAT, "DATE")}),
            _repeat(ws, ROW_TIME, at, ROW_TIME, at + n - 1,
                    {"horizontalAlignment": "CENTER", **_number_format(TIME_FORMAT, "TIME")}),
            _repeat(ws, FIRST_STUDENT_ROW, at, None, at + n - 1, {"horizontalAlignment": "CENTER"}),
        ]})

    # 3. Statuses, the same for every hour of the session.
    updates = []
    for reg_no, status in attendance_records.items():
        row = row_of.get(str(reg_no).strip().upper())
        if row is None:
            continue
        for slot in slots:
            updates.append({"range": rowcol_to_a1(row, existing[slot]), "values": [[status]]})
    ws.batch_update(updates, value_input_option=ValueInputOption.raw)
    log.info("%s: matched %d of %d students, %d hour(s)", tab, len(matched), len(attendance_records), len(slots))

    # Colour the absences. Attendance is already saved, so a problem here is only logged.
    try:
        spreadsheet.batch_update({"requests": _status_colours(ws, attendance_records, row_of,
                                                              [existing[s] for s in slots], absent_format)})
    except Exception:
        log.exception("%s: could not colour the absences", tab)

    # 4. The level's summary tab. Attendance is already saved, so a problem here is only logged.
    try:
        regs = [r for r in reg_col[FIRST_STUDENT_ROW - 1:] if r]
        _ensure_summary_column(spreadsheet, titles, group, tab, academic_year, semester, regs,
                               department=department, threshold=low_attendance)
    except Exception:
        log.exception("%s: could not update the %s summary tab", tab, group)

    return {"matched": matched, "unmatched": unmatched, "tab": tab, "created": created}
