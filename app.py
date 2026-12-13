import streamlit as st

st.set_page_config(page_title="Attendance Scanner | DCS", layout="wide")

import logging
import time
from datetime import date, timedelta

import pandas as pd

import academics
import audit
import auth
import timetable
from config import configure_logging, get_secret, to_local
from db import describe_database, get_engine
from sheets_helper import SheetError, service_account_email, update_attendance
from theme import apply_theme, brand_html, card_page, page_title
from vision_helper import UnreadableFile, analyze_attendance_sheet, is_pdf

log = logging.getLogger("app")

SESSION_TIMEOUT_MINUTES = int(get_secret("SESSION_TIMEOUT_MINUTES", 60))


@st.cache_resource
def startup():
    """Runs once per server process: logging, database tables, first admin, initial courses and staff."""
    configure_logging()
    get_engine()
    log.info("Database: %s", describe_database())
    auth.ensure_bootstrap_admin()
    academics.seed_if_empty()


try:
    startup()
except Exception as e:  # The app cannot work without its database.
    logging.getLogger("app").exception("Startup failed")
    st.error(f"The app could not connect to its database. Check DATABASE_URL.\n\n{e}")
    st.stop()

apply_theme()


# ---------------------------------------------------------------- Helpers

def logout(message: str = ""):
    user = st.session_state.get("user")
    if user and not message:
        audit.log(user["email"], "logout", user["email"])
    st.session_state.clear()
    if message:
        st.session_state.login_notice = message


def flash(message: str):
    """Show a confirmation after the next rerun."""
    st.session_state.flash = message


def clear_scan():
    for key in ("attendance_records", "form_data", "scan_files", "review_editor"):
        st.session_state.pop(key, None)
    for key in [k for k in st.session_state if k.startswith(("pages_", "pagen_", "sheetmode_"))]:
        del st.session_state[key]  # pages added for a sheet


SHEET_TYPES = ["jpg", "jpeg", "png", "webp", "pdf"]
ADD_OPTIONS = {"upload": ":material/upload_file: Upload photos or PDF", "camera": ":material/photo_camera: Take a photo"}


def sheet_input(key: str, help: str) -> list[tuple[str, bytes]]:
    """The pages of one attendance sheet, added by upload or camera. Returns [(file name, bytes)].

    An "Add" menu opens either the upload box or the camera. Everything added is kept in one list
    below, so switching between the two loses nothing. Must be called inside a fragment.
    """
    pages_key, count_key, mode_key = f"pages_{key}", f"pagen_{key}", f"sheetmode_{key}"
    pages = st.session_state.setdefault(pages_key, [])
    added = st.session_state.get(count_key, 0)  # also gives the inputs a fresh key after each addition

    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        st.markdown("Attendance sheet (photos or PDF)", help=help)
        choice = st.menu_button("Add", list(ADD_OPTIONS), format_func=ADD_OPTIONS.get, key=f"{key}_add",
                                icon=":material/attach_file:", help="Upload files, or take photos with this device's camera.")
    if choice:
        st.session_state[mode_key] = choice
    mode = st.session_state.get(mode_key)

    def keep(new_pages, close: bool):
        pages.extend(new_pages)
        st.session_state[count_key] = added + 1
        if close:
            st.session_state.pop(mode_key, None)
        st.rerun(scope="fragment")

    if mode == "upload":
        files = st.file_uploader("Upload the pages", type=SHEET_TYPES, accept_multiple_files=True,
                                 key=f"{key}_files{added}", label_visibility="collapsed")
        if files:
            keep([(f.name, f.getvalue()) for f in files], close=True)
    elif mode == "camera":
        shot = st.camera_input("Photo of the sheet", key=f"{key}_cam{added}", label_visibility="collapsed")
        st.caption("Take one photo per page, with the whole page in view and well lit. Each photo is added below; "
                   "then take the next page.")
        if shot:
            photo_no = sum(1 for name, _ in pages if name.startswith("Camera photo")) + 1
            keep([(f"Camera photo {photo_no}.jpg", shot.getvalue())], close=False)
    if mode and st.button("Close", key=f"{key}_close", type="tertiary", icon=":material/close:"):
        st.session_state.pop(mode_key, None)
        st.rerun(scope="fragment")

    if pages:
        st.caption(f"{len(pages)} page{'s' if len(pages) > 1 else ''} added")
        cols = st.columns(4)
        for i, (name, data) in enumerate(pages):
            with cols[i % 4]:
                if is_pdf(data):
                    st.markdown(f":material/picture_as_pdf: {name}")
                else:
                    try:
                        st.image(data, caption=name)
                    except Exception:  # not an image the browser can show; the scan will say if it can't read it
                        st.markdown(f":material/image_not_supported: {name}")
                if st.button("Remove", key=f"{key}_rm_{i}_{added}", type="tertiary", icon=":material/delete:"):
                    pages.pop(i)
                    st.session_state[count_key] = added + 1
                    st.rerun(scope="fragment")
    return list(pages)


def fmt_time(value) -> str:
    local = to_local(value)
    return local.strftime("%d/%m/%Y %H:%M") if local else "—"


def current_user() -> dict:
    return st.session_state.user


# ---------------------------------------------------------------- Sign-in

def login_page():
    card = card_page("Attendance Scanner", "Sign in with your registered email address.", department_name())
    with card:
        if "login_notice" in st.session_state:
            st.info(st.session_state.pop("login_notice"))
        with st.form("login_form", border=False):
            email = st.text_input("Email", placeholder="name@univ.jfn.ac.lk", autocomplete="username")
            password = st.text_input("Password", type="password", autocomplete="current-password")
            submitted = st.form_submit_button("Sign in", type="primary", width="stretch")

        if submitted:
            try:
                user = auth.authenticate(email, password)
            except auth.AuthError as e:
                st.error(str(e))
                return
            except Exception:
                log.exception("Sign-in failed")
                st.error("Sign-in is unavailable right now. Please try again shortly.")
                return
            st.session_state.user = user
            st.session_state.last_seen = time.time()
            st.rerun()
        st.caption("No account, or forgot your password? Ask the department administrator.")


def password_form(key: str, ask_current: bool) -> bool:
    """New-password form. Returns True once the password has been changed."""
    with st.form(key, clear_on_submit=True, border=ask_current):
        current = st.text_input("Current password", type="password") if ask_current else None
        new_password = st.text_input(
            "New password", type="password", autocomplete="new-password",
            help=f"At least {auth.MIN_PASSWORD_LENGTH} characters, mixing letters with numbers or symbols.",
        )
        confirm = st.text_input("Confirm new password", type="password", autocomplete="new-password")
        submitted = st.form_submit_button("Save password", type="primary")

    if not submitted:
        return False
    if new_password != confirm:
        st.error("The new passwords do not match.")
        return False
    try:
        auth.change_password(current_user()["id"], new_password, current_password=current)
    except auth.AuthError as e:
        st.error(str(e))
        return False
    st.session_state.user["must_change"] = False
    return True


def first_password_page():
    card = card_page("Choose a password", "You signed in with a one-time password. Set your own to continue.",
                     department_name())
    with card:
        if password_form("first_password", ask_current=False):
            flash("Password saved. Welcome!")
            st.rerun()
        if st.button("Sign out", type="tertiary"):
            logout()
            st.rerun()


# ---------------------------------------------------------------- Top bar

def topbar(user, current, missing_count: int = 0):
    links = [("scan", "Scan")]
    if user["role"] == "admin":
        links += [("history", "History"), ("missing", f"Missing ({missing_count})" if missing_count else "Missing"),
                  ("setup", "Setup"), ("users", "Users"), ("activity", "Activity")]

    # Two rows: brand and account menu, then the page links (six links don't fit beside the brand).
    with st.container(key="topbar"):
        brand, account = st.columns([3, 1], vertical_alignment="center")
        brand.markdown(brand_html(department_name()), unsafe_allow_html=True)

        with st.container(horizontal=True, gap="medium", key="topnav"):
            for slug, label in links:
                active = current.url_path == PAGES[slug].url_path
                with st.container(key=f"navon_{slug}" if active else f"nav_{slug}"):
                    st.page_link(PAGES[slug], label=label)

        with account, st.container(horizontal=True, horizontal_alignment="right"):
            with st.popover(user["name"], icon=":material/account_circle:"):
                st.caption("Signed in as")
                st.markdown(f"**{user['email']}**  \n{auth.ROLE_LABELS[user['role']]}")
                st.page_link(PAGES["password"], label="Change password", icon=":material/key:")
                if st.button("Sign out", icon=":material/logout:", width="stretch"):
                    logout()
                    st.switch_page(PAGES["scan"])


# ---------------------------------------------------------------- Scan

def department_name() -> str:
    try:
        return academics.get_general_settings()["department"]
    except Exception:
        # The sign-in page must still show if the database is unreachable.
        return academics.DEFAULT_DEPARTMENT




def course_label(c: dict) -> str:
    return f"{c['code']} · {c['title']}"


def course_card(course: dict, academic_year: str):
    lecturers = academics.lecturers_for(course["id"], academic_year) if academic_year else []
    with st.container(border=True, key="course_card"):
        st.markdown(f"**{course['title']}**")
        st.caption(
            f"{course['code']} · Level {course['level']}{course['stream']} · "
            f"{academics.get_general_settings()['stream_names'].get(course['stream'], course['stream'])} · "
            f"{course['credits']} credits"
        )
        if lecturers:
            st.markdown(f":material/person: {', '.join(lecturers)}")
        else:
            st.caption(f":material/person_off: No lecturer assigned for {academic_year or 'this academic year'}.")
    return lecturers


def scan_form():
    change_mode_button()
    page_title("Enter attendance manually", "Upload a photo or PDF scan of a signed attendance sheet. You can check the result before it is saved.")
    scan_inputs()


@st.fragment
def scan_inputs():
    """The scan form. A fragment, so changing a field reruns only the form and not the whole page."""
    st.session_state.last_seen = time.time()  # main() is skipped on fragment reruns; filling in the form counts as activity
    user = current_user()
    term_year, term_sem = academics.get_term()
    courses = academics.list_courses(active_only=True)

    with st.container(key="narrow"):
        if not term_year:
            st.info("The current academic year and semester have not been set. "
                    + ("Set them under **Setup**." if user["role"] == "admin" else "Ask an administrator to set them."))
        if not courses:
            st.warning("No courses have been set up yet. "
                       + ("Add them under **Setup**." if user["role"] == "admin" else "Ask an administrator to add them."))
            return

        c1, c2 = st.columns(2)
        academic_year = c1.text_input("Academic year", value=term_year, placeholder="20xx/20yy",
                                      help="Filled in from the current term set by an administrator.").strip()
        semester = c2.selectbox("Semester", academics.SEMESTERS,
                                index=academics.SEMESTERS.index(term_sem) if term_sem in academics.SEMESTERS else 0,
                                format_func=lambda v: f"Semester {v}")

        groups = sorted({f"{c['level']}{c['stream']}" for c in courses}, key=lambda g: (g[0], "SGMX".find(g[1])))
        c1, c2 = st.columns([1, 3])
        group = c1.selectbox("Level", ["All"] + groups)
        shown = [c for c in courses if group == "All" or f"{c['level']}{c['stream']}" == group]
        course = c2.selectbox("Course", shown, index=None, format_func=course_label,
                              placeholder="Choose or type a course code")
        year_ok = True
        try:
            academics.validate_academic_year(academic_year)
        except academics.SetupError:
            year_ok = False
        lecturer_year = academic_year if year_ok else term_year
        lecturers = course_card(course, lecturer_year) if course else []
        sheet_id = ""
        if course and year_ok:
            sheet_id = academics.attendance_sheet_for(course["level"], academic_year, semester)
            if not sheet_id:
                st.warning(f"No attendance sheet is set for Level {course['level']} in {academic_year} Semester {semester}. "
                           + ("Add it under **Setup → Academic term**." if user["role"] == "admin"
                              else "Ask an administrator to add it."))

        c3, c4, c5, c6 = st.columns([3, 3, 3, 2])
        session_type = c3.selectbox("Session type", ["Theory", "Practical"])
        date_val = c4.date_input("Date", format="DD/MM/YYYY", max_value=date.today())
        time_val = c5.time_input("Start time", step=timedelta(minutes=15))
        hours = c6.number_input("Hours", min_value=1, max_value=4, value=1, step=1,
                                help="Each hour is one column in the attendance sheet, e.g. 3 for a 9 AM - 12 noon practical.")

        options = academics.lecturer_options(course["id"], lecturer_year) if course and lecturer_year else []
        if options:
            taken_by = st.selectbox(
                "Taken by", options, format_func=lambda m: m["name"] + (f" ({m['short_code']})" if m["short_code"] else ""),
                help="Written in row 3 of the course tab, as the lecturer's timetable initials.")
            lecturer_code = taken_by["short_code"] or taken_by["name"]
        else:
            lecturer_code = st.text_input("Taken by", placeholder="Initials, e.g. AR, or Visiting",
                                          help="Written in row 3 of the course tab.").strip()

        scan_files = sheet_input(
            "manual", help="Add every page of the sheet, e.g. one photo per page for a large class. "
                           "A PDF can have several pages; every page is read.")
        submitted = st.button("Scan sheet", type="primary", icon=":material/document_scanner:")

        if not submitted:
            return
        if not year_ok:
            st.error("Enter the academic year as 20xx/20yy, for example 2025/2026.")
            return
        if not course:
            st.error("Choose a course.")
            return
        run_scan(parts=[(course, scan_files)], lecturer_code=lecturer_code,
                 academic_year=academic_year, semester=semester, session_type=session_type,
                 date_val=date_val, time_val=time_val, hours=hours)


def run_scan(*, parts, lecturer_code, academic_year, semester, session_type, date_val, time_val, hours):
    """Read the uploaded sheet(s) and open the review page; shows what is wrong instead if it can't.

    parts: [(course, files)], one per course of the session. A session shared by several groups
    (e.g. 3G & 3S) has one course and one signed sheet per group, so each sheet's students are saved
    in its own course's tab. Groups that chose the same course (a joint course) share one entry.
    """
    merged: dict[int, tuple[dict, list]] = {}
    for course, files in parts:
        if course["id"] in merged:
            merged[course["id"]][1].extend(files)
        else:
            merged[course["id"]] = (course, list(files))
    parts = list(merged.values())
    shared = len(parts) > 1

    targets = []
    for c, _ in parts:
        sheet_id = academics.attendance_sheet_for(c["level"], academic_year, semester)
        targets.append({"code": c["code"], "title": c["title"], "group": academics.group_label(c["level"], c["stream"]),
                        "sheet_id": sheet_id, "lecturers": academics.lecturers_for(c["id"], academic_year)})
    if missing := sorted({f"Level {t['group'][:1]}" for t in targets if not t["sheet_id"]}):
        st.error(f"{' and '.join(missing)} {'has' if len(missing) == 1 else 'have'} no attendance sheet for "
                 f"{academic_year} Semester {semester}, so nothing could be saved.")
        return
    if empty := [c["code"] for c, files in parts if not files]:
        st.error("Add the attendance sheet first" + (f" for {' and '.join(empty)}" if shared else "")
                 + ": use **Add** to upload photos or a PDF, or take photos.")
        return

    records_by_code, shown_files = {}, []
    for (course, files), t in zip(parts, targets):
        where = f" for {t['code']}" if shared else ""
        with st.spinner(f"Reading the sheet{where}..." if len(files) == 1 else f"Reading {len(files)} files{where}..."):
            try:
                records = analyze_attendance_sheet(files)
            except UnreadableFile as e:
                st.error(f"{t['code']}: {e}" if shared else str(e))
                return
            except Exception:
                log.exception("Scan failed")
                st.error(f"The sheet{where} could not be read right now. Please try again in a moment.")
                return
        if not records:
            st.warning(f"No attendance records were found in the upload{where}. "
                       "Try clearer, well-lit photos or scans.")
            return
        records_by_code[t["code"]] = records
        shown_files += [(f"{t['code']} · {name}" if shared else name, data) for name, data in files]

    st.session_state.attendance_records = records_by_code
    st.session_state.scan_files = shown_files
    st.session_state.form_data = {
        "courses": targets,
        "course_code": " & ".join(t["code"] for t in targets),
        "course_title": " & ".join(dict.fromkeys(t["title"] for t in targets)),
        "lecturer_code": lecturer_code,
        "start_time": time_val,
        "hours": int(hours),
        "academic_year": academic_year,
        "semester": semester,
        "session_date": date_val,
        "date": date_val.strftime("%d/%m/%Y"),
        "day": date_val.strftime("%a"),
        "time": time_val.strftime("%I:%M %p").lstrip("0"),  # e.g. 4:00 PM
        "session_type": session_type,
    }
    st.rerun()


# ---------------------------------------------------------------- Scan: choosing how to enter

def scan_mode_chooser():
    page_title("Scan attendance", "Upload photos or PDF scans of signed attendance sheets. "
                                  "You can check each result before it is saved.")
    c1, c2 = st.columns(2)
    with c1, st.container(border=True, height="stretch", key="mode_timetable"):
        st.markdown("**:material/calendar_month: From the timetable**")
        st.caption("Choose a date to list that day's timetabled sessions with the course, time and lecturer "
                   "filled in, then upload the sheet for each one.")
        if st.button("Use the timetable", type="primary", width="stretch"):
            st.session_state.scan_mode = "timetable"
            st.rerun()
    with c2, st.container(border=True, height="stretch", key="mode_manual"):
        st.markdown("**:material/edit_note: Enter manually**")
        st.caption("Choose the course, date and time yourself, e.g. for an extra or rescheduled session "
                   "that is not in the timetable.")
        if st.button("Enter manually", width="stretch"):
            st.session_state.scan_mode = "manual"
            st.rerun()


def change_mode_button():
    if st.button("Change how to enter", icon=":material/arrow_back:", type="tertiary", key="change_mode"):
        st.session_state.pop("scan_mode", None)
        st.rerun()


# ---------------------------------------------------------------- Scan: from the timetable

SESSION_BADGES = {
    "saved": ":green-badge[:material/check: Saved]",
    "not_held": ":gray-badge[Not held]",
    "pending": ":orange-badge[Not entered]",
}


def timetable_scan():
    change_mode_button()
    page_title("Scan from the timetable", "Choose a date to list its timetabled sessions. Upload the signed sheet "
                                          "for each session; you can check each result before it is saved.")
    timetable_sessions()


@st.fragment
def timetable_sessions():
    """The day's sessions. A fragment, so changing a field reruns only this part of the page."""
    st.session_state.last_seen = time.time()
    user = current_user()
    # The date is kept while a session is reviewed, so the same day comes back after saving.
    if "tt_date" not in st.session_state:
        st.session_state.tt_date = st.session_state.get("tt_day", date.today())
    with st.container(key="narrow_tt_date"):
        day = st.date_input("Date", key="tt_date", format="DD/MM/YYYY", max_value=date.today())
    st.session_state.tt_day = day

    with st.spinner("Reading the timetable..."):
        try:
            info = timetable.sessions_on(day)
        except Exception:
            log.exception("Listing the timetable failed")
            info = {"status": "error", "message": "The timetable could not be read right now."}
    if info["status"] != "ok":
        hint = " Set it under **Setup → Academic term**." if user["role"] == "admin" else " Ask an administrator to set it."
        if info["status"] == "error" and info.get("fixable"):
            hint = (" Check the timetable sheet and **Timetable tabs to read** under **Setup → Academic term**."
                    if user["role"] == "admin" else " Ask an administrator to check the timetable settings.")
        st.info(info["message"] + (hint if info["status"] != "error" or info.get("fixable") else "")
                + " You can still enter attendance manually.")
        return
    for w in info["warnings"]:
        st.warning(w)
    if info["holiday"]:
        st.info(f"{day:%A %d/%m/%Y} is marked as a day without classes: {info['holiday']}.")

    sessions = info["sessions"]
    if not sessions:
        st.info(f"No timetabled sessions on {day:%A %d/%m/%Y}.")
    else:
        saved = sum(s["status"] == "saved" for s in sessions)
        pending = sum(s["status"] == "pending" for s in sessions)
        st.caption(f"{day:%A %d/%m/%Y} &middot; {len(sessions)} session{'s' if len(sessions) != 1 else ''} "
                   f"&middot; {saved} saved &middot; {pending} not entered &middot; "
                   f"{info['academic_year']} Semester {info['semester']}")
        unmatched = sum(1 for s in sessions if not s["candidates"])
        if unmatched:
            st.caption(f"{unmatched} session{'s' if unmatched > 1 else ''} could not be matched to a course: "
                       "choose the course and lecturer on the card. "
                       + ("To fill them in automatically, give staff their timetable initials (Setup → Staff) and "
                          "assign them to courses (Setup → Course lecturers)." if user["role"] == "admin" else ""))
        courses = {c["code"]: c for c in academics.list_courses()}
        for i, s in enumerate(sessions):
            timetable_session_card(f"tt_{day:%Y%m%d}_{i}", s, courses, info["academic_year"], info["semester"])


def taken_by_input(key: str, course, academic_year: str, initials: str) -> str:
    """Who took the session: the course's lecturers first, then other current staff, or typed initials."""
    def label(m):
        return m["name"] + (f" ({m['short_code']})" if m["short_code"] else "")

    people = academics.lecturer_options(course["id"], academic_year) if course else []
    names = {label(m) for m in people}
    people += [m for m in academics.list_staff(active_only=True) if label(m) not in names]
    codes = {label(m): m["short_code"] or m["name"] for m in people}
    options = list(codes)
    match = next((i for i, m in enumerate(people)
                  if initials and (m["short_code"] or "").upper() == initials.upper()), None)
    if match is None and initials:
        options.insert(0, initials)  # as written in the timetable
        match = 0
    chosen = st.selectbox("Taken by", options, index=match, accept_new_options=True,
                          key=f"{key}_by_{course['id'] if course else 0}",
                          placeholder="Choose, or type initials, e.g. AR or Visiting",
                          help="Written in row 3 of the course tab, as the lecturer's timetable initials.")
    return codes.get(chosen, (chosen or "").strip())


def session_courses(key: str, s: dict, courses: dict) -> list[dict]:
    """The course of a timetable session for one group: chosen already when the timetable points to one."""
    known = [courses[c] for c in s["candidates"] if c in courses]
    if len(known) == 1:
        return known  # nothing to choose
    options = known + [c for c in courses.values() if c["is_active"] and c not in known
                       and f"{c['level']}{c['stream']}" in s["groups"]]
    if not options:
        options = [c for c in courses.values() if c["is_active"]]
    groups = " & ".join(s["groups"])
    course = st.selectbox(
        "Course", options, index=None, format_func=course_label, key=f"{key}_courses",
        placeholder="Which course was this session?",
        help="The timetable entry can stand for more than one course." if known else f"Courses of {groups or 'every level'}.")
    return [course] if course else []


def shared_session_parts(key: str, s: dict, courses: dict) -> list[tuple[str, dict | None, list]]:
    """A session shared by several groups (e.g. 3G & 3S): a course and a signed sheet for each group.

    Returns [(group, course, files)]. Each group signs its own sheet, so each sheet's students are saved
    in its course's tab, which is created from that sheet the first time.
    """
    known = [courses[c] for c in s["candidates"] if c in courses]
    parts = []
    for g in s["groups"]:
        level = g[0]
        mine = [c for c in known if f"{c['level']}{c['stream']}" == g]
        if not mine and len(known) == 1 and str(known[0]["level"]) == level:
            mine = known  # one course for the whole session, e.g. a joint course
        options = mine + [c for c in courses.values() if c["is_active"] and c not in mine
                          and f"{c['level']}{c['stream']}" == g]
        options += [c for c in courses.values() if c["is_active"] and c not in options and str(c["level"]) == level]
        with st.container(border=True, key=f"{key}_part_{g}"):
            st.markdown(f"**{g}**")
            course = st.selectbox(
                f"Course of {g}", options, index=0 if len(mine) == 1 else None, format_func=course_label,
                key=f"{key}_course_{g}", placeholder=f"Which course did {g} have?",
                help="If both groups had the same course, choose it for each; their sheets are saved together.")
            files = sheet_input(f"{key}_{g}", help=f"The sheet {g} signed. Add every page; a PDF can have several pages.")
        parts.append((g, course, files))
    return parts


def timetable_session_card(key: str, s: dict, courses: dict, academic_year: str, semester: str):
    user = current_user()
    hours = min(max(int(s.get("hours", 1)), 1), 4)
    with st.container(border=True, key=key):
        st.markdown(f"**{s['time']}** &middot; **{s['courses']}** &middot; {s['kind']} &middot; "
                    f"{hours} hour{'s' if hours > 1 else ''} &nbsp; {SESSION_BADGES[s['status']]}")
        details = [s["titles"], s["lecturer_name"], f"Timetable: {s['label']}"]
        if s["reason"]:
            details.append(s["reason"])
        st.caption(" · ".join(d for d in details if d))
        if s["unmatched"]:
            st.caption(f":material/info: Not matched to a course ({s['unmatched']}). Choose the course below.")

        if s["status"] != "pending":
            label = "Scan again" if s["status"] == "saved" else "Scan anyway"
            if not st.toggle(label, key=f"{key}_again"):
                return

        shared = len(s["groups"]) > 1
        if shared:
            st.caption(f"Shared by {' & '.join(s['groups'])}: choose each group's course and add the sheet it signed.")
            parts = shared_session_parts(key, s, courses)
            chosen = [c for _, c, _ in parts if c]
        else:
            chosen = session_courses(key, s, courses)
        course = chosen[0] if chosen else None  # whose lecturers are offered under "Taken by"

        with st.expander("Session details from the timetable", expanded=bool(s["unmatched"])):
            c1, c2, c3 = st.columns([3, 3, 2])
            session_type = c1.selectbox("Session type", ["Theory", "Practical"],
                                        index=1 if s["kind"] == "Practical" else 0, key=f"{key}_type")
            time_val = c2.time_input("Start time", value=s["start"], step=timedelta(minutes=15), key=f"{key}_time")
            hours = c3.number_input("Hours", min_value=1, max_value=4, value=hours, step=1, key=f"{key}_hours")
            lecturer_code = taken_by_input(key, course, academic_year, s["lecturer"])

        if not shared:
            scan_files = sheet_input(key, help="Add every page of the sheet. A PDF can have several pages; "
                                               "every page is read.")
        if not st.button("Scan sheets" if shared else "Scan sheet", type="primary",
                         icon=":material/document_scanner:", key=f"{key}_scan"):
            return
        if shared:
            if no_course := [g for g, c, _ in parts if not c]:
                st.error(f"Choose the course of {' and '.join(no_course)}.")
                return
            if no_sheet := [g for g, _, files in parts if not files]:
                st.error(f"Add the sheet {' and '.join(no_sheet)} signed.")
                return
            scan_parts = [(c, files) for _, c, files in parts]
        else:
            if not chosen:
                st.error("Choose the course of this session.")
                return
            scan_parts = [(chosen[0], scan_files)]
        run_scan(parts=scan_parts, lecturer_code=lecturer_code, academic_year=academic_year, semester=semester,
                 session_type=session_type, date_val=s["date"], time_val=time_val, hours=hours)


def review_page():
    fd = st.session_state.form_data
    subtitle = (
        f"{fd['course_code']} {fd['course_title']} &middot; {fd['academic_year']} Semester {fd['semester']}<br>"
        f"{fd['session_type']} &middot; {fd['day']} {fd['date']} &middot; {fd['time']}"
        f" &middot; {fd['hours']} hour{'s' if fd['hours'] > 1 else ''}"
    )
    if fd["lecturer_code"]:
        subtitle += f" &middot; {fd['lecturer_code']}"
    page_title("Review attendance", subtitle)

    previous = [
        s for t in fd["courses"] for s in audit.list_submissions(t["code"], fd["session_date"], fd["session_date"])
        if s["session_time"] == fd["time"]
    ]
    if previous:
        p = previous[0]
        st.warning(
            f"This session was already saved by {p['saved_by']} on {fmt_time(p['saved_at'])}. "
            "Saving again will overwrite the statuses in that column."
        )
    shared = len(fd["courses"]) > 1
    if shared:
        st.info("This session is shared by " + " and ".join(f"**{t['code']}** ({t['group']})" for t in fd["courses"])
                + ". Each group's sheet is saved in its own course's tab.")

    table = pd.DataFrame(
        [
            {"Course": code, "Reg. No.": reg, "Status": "Present" if status == "P" else "Absent"}
            for code, records in st.session_state.attendance_records.items()
            for reg, status in sorted(records.items())
        ]
    )
    if not shared:
        table = table.drop(columns="Course")

    photo_col, table_col = st.columns([5, 6], gap="large")
    with photo_col:
        scan_files = st.session_state.get("scan_files", [])
        for i, (name, scan) in enumerate(scan_files, start=1):
            caption = name if len(scan_files) > 1 else "Uploaded sheet"
            if is_pdf(scan):
                st.info(f"{caption} is a PDF. Open it to compare with the table.", icon=":material/picture_as_pdf:")
                st.download_button("Open PDF", scan, file_name=name or "attendance_sheet.pdf", mime="application/pdf",
                                   icon=":material/open_in_new:", key=f"open_pdf_{i}")
            else:
                st.image(scan, caption=caption)
    with table_col:
        summary = st.container()
        edited = st.data_editor(
            table,
            key="review_editor",
            hide_index=True,
            width="stretch",
            disabled=["Course", "Reg. No."],
            column_config={
                "Status": st.column_config.SelectboxColumn(options=["Present", "Absent"], required=True),
            },
        )
        present = int((edited["Status"] == "Present").sum())
        with summary:
            m1, m2, m3 = st.columns(3)
            m1.metric("Students", len(edited))
            m2.metric("Present", present)
            m3.metric("Absent", len(edited) - present)
        st.caption("Compare with the sheet and click a status to correct it before saving.")

        with st.container(horizontal=True, horizontal_alignment="right"):
            discard = st.button("Discard")
            save = st.button("Save to Google Sheet", type="primary", icon=":material/check:")

    if discard:
        clear_scan()
        st.rerun()
    if save:
        only = fd["courses"][0]["code"]
        by_code: dict[str, dict] = {t["code"]: {} for t in fd["courses"]}
        for _, row in edited.iterrows():
            by_code[row["Course"] if shared else only][row["Reg. No."]] = "P" if row["Status"] == "Present" else "Ab"
        save_attendance(fd, by_code)


def save_attendance(fd: dict, records_by_code: dict):
    """Save each course's students (from its own sheet) in that course's tab."""
    user = current_user()
    general = academics.get_general_settings()
    shared = len(fd["courses"]) > 1
    saved, problems = [], []  # (course, result, records) and messages
    with st.spinner("Saving to Google Sheet..."):
        for t in fd["courses"]:
            records = records_by_code.get(t["code"], {})
            try:
                result = update_attendance(
                    sheet_id=t["sheet_id"], group=t["group"],
                    course_code=t["code"], course_title=t["title"],
                    academic_year=fd["academic_year"], semester=fd["semester"],
                    session_type=fd["session_type"], lecturer=fd["lecturer_code"],
                    session_date=fd["session_date"], start_time=fd["start_time"], hours=fd["hours"],
                    attendance_records=records,
                    department=general["department"], low_attendance=general["low_attendance"] / 100,
                    absent_format={"style": general["absent_style"], "fill": general["absent_fill"],
                                   "font": general["absent_font"]},
                )
                saved.append((t, result, records))
            except SheetError as e:
                problems.append(f"{t['code']}: {e}" if shared else str(e))
            except Exception:
                log.exception("Saving %s to Google Sheets failed", t["code"])
                problems.append(f"{t['code']}: could not reach Google Sheets." if shared
                                else "Could not reach Google Sheets. Nothing was saved; please try again.")

    if not saved:
        for message in problems:
            st.error(message)
        return

    unmatched = []
    for t, result, records in saved:
        unmatched += result["unmatched"]
        try:
            audit.save_submission(
                course_code=t["code"],
                session_type=fd["session_type"],
                session_date=fd["session_date"],
                session_time=fd["time"],
                hours=fd["hours"],
                academic_year=fd["academic_year"],
                semester=fd["semester"],
                records=records,
                unmatched=result["unmatched"],
                saved_by=user["email"],
            )
        except Exception:
            # The sheet is already updated; don't make the user save twice.
            log.exception("Attendance saved to the sheet but not recorded in the database")

    refresh_missing()
    clear_scan()
    tabs = [result["tab"] for _, result, _ in saved]
    if unmatched:
        st.session_state.unmatched_notice = (" / ".join(tabs), unmatched)
    if problems:
        st.session_state.save_problems = problems
    if shared:
        flash(f"Attendance saved ({fd['date']}): " + "; ".join(
            f"{t['code']} {len(result['matched'])} students in '{result['tab']}'"
            + (" (new tab)" if result["created"] else "") for t, result, _ in saved) + ".")
    else:
        t, result, _ = saved[0]
        flash(f"Attendance saved for {t['code']} ({fd['date']}) in the '{result['tab']}' tab"
              + (", which was created with the students on this sheet." if result["created"] else "."))
    st.rerun()


def unmatched_notice():
    if "save_problems" in st.session_state:
        with st.container(key="narrow_problems"):
            st.error("Not saved: " + " ".join(st.session_state.save_problems)
                     + " The other course(s) were saved; fix this and scan the sheet again for the rest.")
            if st.button("Dismiss", type="tertiary", key="dismiss_problems"):
                del st.session_state.save_problems
                st.rerun()
    if "unmatched_notice" not in st.session_state:
        return
    course, regs = st.session_state.unmatched_notice
    with st.container(key="narrow_notice"):
        st.warning(
            f"{len(regs)} registration number(s) were not found in the '{course}' tab"
            + ("s" if " / " in course else "") + " and were not saved: "
            + ", ".join(regs)
            + ". Add them to the sheet or check how they were read, then scan again."
        )
        if st.button("Dismiss", type="tertiary"):
            del st.session_state.unmatched_notice
            st.rerun()


# ---------------------------------------------------------------- History

def history_page():
    user = current_user()
    page_title("History", "Attendance saved through this app.")

    c0, c1, c2, c3 = st.columns([2, 3, 2, 2])
    years = audit.academic_years()
    year = c0.selectbox("Academic year", ["All years"] + years)
    courses = audit.course_codes()
    course = c1.selectbox("Course", ["All courses"] + courses)
    start = c2.date_input("From", value=date.today() - timedelta(days=180), format="DD/MM/YYYY")
    end = c3.date_input("To", value=date.today(), format="DD/MM/YYYY")
    mine_only = user["role"] != "admin" or st.toggle("Only sessions I saved", value=False)

    rows = audit.list_submissions(
        course_code=None if course == "All courses" else course,
        start=start, end=end,
        saved_by=user["email"] if mine_only else None,
        academic_year=None if year == "All years" else year,
    )
    if not rows:
        st.info("No saved attendance matches these filters.")
        return

    table = pd.DataFrame(
        [
            {
                "Year": r["academic_year"],
                "Sem.": r["semester"],
                "Course": r["course_code"],
                "Type": r["session_type"],
                "Date": r["session_date"].strftime("%d/%m/%Y"),
                "Time": r["session_time"],
                "Present": r["present"],
                "Absent": r["absent"],
                "Not in sheet": len(r["unmatched"].split(", ")) if r["unmatched"] else 0,
                "Saved by": r["saved_by"],
                "Saved at": fmt_time(r["saved_at"]),
            }
            for r in rows
        ]
    )
    st.dataframe(
        table, hide_index=True, width="stretch",
        column_config={
            "Sem.": st.column_config.TextColumn(width="small"),
            "Type": st.column_config.TextColumn(width="small"),
            "Present": st.column_config.NumberColumn(width="small"),
            "Absent": st.column_config.NumberColumn(width="small"),
            "Not in sheet": st.column_config.NumberColumn(width="small"),
        },
    )
    st.download_button(
        "Download CSV", table.to_csv(index=False).encode("utf-8"),
        file_name="attendance_history.csv", mime="text/csv", icon=":material/download:",
    )
    st.caption("Each student's status is in the course's tab of the Google Sheet.")


# ---------------------------------------------------------------- Missing attendance (admins)

@st.cache_data(ttl=300, show_spinner=False)
def cached_missing_report():
    return timetable.missing_report()


def refresh_missing(reload_timetable: bool = False):
    cached_missing_report.clear()
    if reload_timetable:
        timetable._cache.clear()


def missing_page(report: dict):
    if report["status"] != "ok":
        page_title("Missing attendance")
        st.info(f"{report['message']} An admin can set this under **Setup → Academic term**." if report["status"] != "error"
                else report["message"])
        return

    cutoff = report["cutoff"]
    missing = report["missing"]
    page_title(
        "Missing attendance",
        f"Timetabled sessions with no attendance saved, up to {cutoff:%a %d/%m/%Y, %I:%M %p} &middot; "
        f"{report['academic_year']} Semester {report['semester']}. A session leaves this list once its "
        "attendance is saved.",
    )
    for w in report["warnings"]:
        st.warning(w)

    with st.container(horizontal=True, vertical_alignment="center"):
        groups = sorted({g for m in missing for g in m["groups"]}, key=lambda g: (g[0], "SGMX".find(g[1])))
        group = (st.segmented_control("Level", ["All"] + groups, default="All", key="missing_group",
                                      label_visibility="collapsed") or "All") if missing else "All"
        if st.button("Refresh", icon=":material/refresh:", type="tertiary"):
            refresh_missing(reload_timetable=True)
            st.rerun()

    shown = [m for m in missing if group == "All" or group in m["groups"]]
    if not shown:
        st.success("All timetabled sessions so far have attendance saved.")
    else:
        by_day: dict[date, list[dict]] = {}
        for m in sorted(shown, key=lambda m: (m["date"], m["start"]), reverse=True):  # most recent day first
            by_day.setdefault(m["date"], []).append(m)
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
            st.caption(f"{len(shown)} missing on {len(by_day)} day{'s' if len(by_day) != 1 else ''}")
            if st.button(f"Delete all {len(shown)}" + ("" if group == "All" else f" of {group}"),
                         key="miss_del_all", type="tertiary", icon=":material/delete_sweep:"):
                confirm_delete_missing_dialog(shown)
        for i, (day, items) in enumerate(by_day.items()):
            with st.expander(f"**{day:%a %d/%m/%Y}** · {len(items)} missing", expanded=i < 3):
                for j, m in enumerate(sorted(items, key=lambda m: m["start"])):
                    missing_row(f"miss_{day:%Y%m%d}_{j}", m)
                if len(items) > 1 and st.button("Delete all for this day", key=f"miss_del_day_{day:%Y%m%d}",
                                                type="tertiary", icon=":material/delete_sweep:"):
                    delete_missing(items)

        table = pd.DataFrame([
            {"Date": m["date"].strftime("%d/%m/%Y"), "Day": m["date"].strftime("%a"), "Time": m["time"],
             "Timetable": m["label"], "Course": m["courses"], "Title": m["titles"], "Lecturer": m["lecturer_name"]}
            for m in shown
        ])
        st.download_button("Download CSV", table.to_csv(index=False).encode("utf-8"),
                           file_name=f"missing_attendance_{cutoff:%Y-%m-%d}.csv", mime="text/csv",
                           icon=":material/download:", type="tertiary")

    if report["unresolved"]:
        with st.expander(f"Timetable entries not checked ({len(report['unresolved'])})"):
            st.caption("These can't be matched to a course, so their attendance isn't checked. Give the lecturer "
                       "timetable initials (Setup → Staff) and assign them to the course (Setup → Course lecturers).")
            st.dataframe(pd.DataFrame([{"Entry": k, "Why": v} for k, v in sorted(report["unresolved"].items())]),
                         hide_index=True, width="stretch")

    holiday_form()
    exemptions_list(report["start_date"])


def missing_row(key: str, m: dict):
    """One missing session: what it is, a link to scan it from the timetable, and Delete."""
    c1, c2, c3 = st.columns([6, 2, 2], vertical_alignment="center")
    course = m["courses"] or m["label"]
    detail = " · ".join(x for x in (m["titles"], m["lecturer_name"]) if x)
    c1.markdown(f"**{m['time']}** &middot; {course}" + (f"  \n<small>{detail}</small>" if detail else ""),
                unsafe_allow_html=True)
    if c2.button("Scan", key=f"{key}_scan", icon=":material/document_scanner:", width="stretch"):
        clear_scan()
        st.session_state.scan_mode = "timetable"
        st.session_state.tt_day = m["date"]  # the timetable scan opens on this day
        st.session_state.pop("tt_date", None)
        st.switch_page(PAGES["scan"])
    if c3.button("Delete", key=f"{key}_del", icon=":material/delete:", type="tertiary", width="stretch",
                 help="Remove it from this list, e.g. a cancelled class. You can undo this under Deleted sessions."):
        delete_missing([m])


@st.dialog("Delete from the missing list")
def confirm_delete_missing_dialog(items: list[dict]):
    days = len({m["date"] for m in items})
    st.write(f"Delete all {len(items)} sessions on {days} day{'s' if days != 1 else ''} from the missing list? "
             "Use this to clear sessions that will not be entered, e.g. from before the app was in use. "
             "You can restore them under **Deleted sessions and days without classes**.")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Cancel"):
            st.rerun()
        if st.button(f"Delete {len(items)}", type="primary"):
            delete_missing(items)


def delete_missing(items: list[dict]):
    timetable.add_exemptions([(m["date"], m["label"], m["time"]) for m in items],
                             "Deleted from the missing list", current_user()["email"])
    refresh_missing()
    flash(f"Deleted {len(items)} session{'s' if len(items) > 1 else ''} from the missing list.")
    st.rerun()


def holiday_form():
    with st.expander("Mark a holiday or day without classes"), \
            st.form("holiday_form", border=False, clear_on_submit=True):
        c1, c2, c3 = st.columns([2, 3, 2], vertical_alignment="bottom")
        day = c1.date_input("Date", format="DD/MM/YYYY")
        reason = c2.text_input("Reason", placeholder="e.g. Poya day, university closed")
        if c3.form_submit_button("Mark day as no classes", width="stretch"):
            timetable.add_exemptions([(day, "*", "")], reason.strip() or "No classes", current_user()["email"])
            refresh_missing()
            flash(f"{day:%d/%m/%Y} marked as a day without classes.")
            st.rerun()


def exemptions_list(start: date):
    exemptions = timetable.list_exemptions(start)
    if not exemptions:
        return
    with st.expander(f"Deleted sessions and days without classes ({len(exemptions)})"):
        for e in exemptions:
            c1, c2 = st.columns([5, 1], vertical_alignment="center")
            what = "All classes" if e["course_code"] == "*" else f"{e['start_time']} · {e['course_code']}"
            c1.markdown(f"{e['session_date']:%a %d/%m/%Y} &middot; **{what}** &middot; {e['reason']} "
                        f"<span style='color:#6b7280'>({e['created_by']})</span>", unsafe_allow_html=True)
            if c2.button("Undo", key=f"undo_exempt_{e['id']}", type="tertiary"):
                timetable.remove_exemption(e["id"], current_user()["email"])
                refresh_missing()
                st.rerun()


# ---------------------------------------------------------------- Setup (admins)

def _editor_changes(original: pd.DataFrame, edited: pd.DataFrame) -> tuple[list[dict], list[int]]:
    """Rows to save (new rows have id None) and ids of deleted rows, from a data editor."""
    rows = []
    for row in edited.to_dict("records"):
        # Empty cells come back as NaN, which would otherwise be saved as the text "nan".
        row = {k: (None if pd.api.types.is_scalar(v) and pd.isna(v) else v) for k, v in row.items()}
        rid = row.get("id")
        row["id"] = int(rid) if rid is not None else None
        rows.append(row)
    kept = {r["id"] for r in rows if r["id"]}
    deleted = [int(i) for i in original["id"] if int(i) not in kept]
    return rows, deleted


@st.dialog("Confirm deletion")
def confirm_delete_dialog(what: str, count: int, on_confirm):
    st.write(f"Delete {count} {what}? Their lecturer assignments are deleted too. "
             "Saved attendance history is not affected.")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Cancel"):
            st.rerun()
        if st.button("Delete and save", type="primary"):
            on_confirm()
            st.rerun()


def _save_with_feedback(save_fn, rows, deleted, what):
    def run():
        try:
            flash(f"{what.capitalize()} saved: {save_fn(rows, deleted, current_user()['email'])}")
            refresh_missing()
        except academics.SetupError as e:
            st.session_state.setup_error = str(e)
        except Exception:
            log.exception("Saving %s failed", what)
            st.session_state.setup_error = f"Could not save the {what}. Check for duplicate codes and try again."
    if deleted:
        confirm_delete_dialog(what, len(deleted), run)
    else:
        run()
        st.rerun()


def term_tab():
    user = current_user()
    year, sem = academics.get_term()
    details = academics.get_term_details(year, sem)
    sa_email = service_account_email() or "the app’s service account"
    st.markdown("The academic year and semester are filled in automatically on the scan form until you change them here.")
    if year:
        st.markdown(f"Current term: **{year}, Semester {sem}**")
    with st.form("term_form", border=True):
        c1, c2 = st.columns(2)
        new_year = c1.text_input("Academic year", value=year, placeholder="20xx/20yy")
        new_sem = c2.selectbox("Semester", academics.SEMESTERS, format_func=lambda v: f"Semester {v}",
                               index=academics.SEMESTERS.index(sem) if sem in academics.SEMESTERS else 0)
        c3, c4 = st.columns(2)
        start = c3.date_input("Semester starts", value=details["start_date"], format="DD/MM/YYYY",
                              help="Missing attendance is checked from this date.")
        end = c4.date_input("Semester ends (optional)", value=details["end_date"], format="DD/MM/YYYY")
        sheet = st.text_input(
            "Timetable Google Sheet ID", value=details["timetable_sheet"],
            placeholder="e.g. 1AbCdEf... (a full link also works)",
            help="The part of the sheet's link between /d/ and /edit. The app reads the sheet as it is now, so "
                 f"keep editing the same sheet during the semester. Share it with {sa_email} (Viewer is enough).",
        )
        tabs = st.text_input("Timetable tabs to read", value=details["timetable_tabs"], placeholder="All tabs",
                             help="Tab names separated by commas, e.g. Level 1S, Level 2S. Leave empty to read every tab.")

        st.markdown("**Attendance sheets**")
        st.caption("A Google Sheet per level for this semester, with a tab per course (e.g. `CSC203S2`) and a "
                   f"summary tab per stream (e.g. `2S _Summary`); missing tabs are created. Share each with {sa_email} as Editor.")
        attendance_sheets = {}
        for i, level in enumerate(academics.LEVELS):
            if i % 2 == 0:
                cols = st.columns(2)  # a row per two levels, so they read 1, 2 / 3, 4
            attendance_sheets[level] = cols[i % 2].text_input(
                f"Level {level} sheet ID", value=details["attendance_sheets"][level],
                placeholder="Sheet ID or link")
        save = st.form_submit_button("Save term", type="primary")
    if save:
        try:
            academics.save_term_details(new_year, new_sem, start, end, timetable.sheet_id(sheet), tabs,
                                        attendance_sheets, user["email"])
            academics.set_term(new_year, new_sem, user["email"])
            refresh_missing(reload_timetable=True)
            flash(f"Current term set to {new_year.strip()}, Semester {new_sem}.")
            st.rerun()
        except academics.SetupError as e:
            st.error(str(e))

    c1, c2 = st.columns(2)
    if year:
        nxt_year, nxt_sem = academics.next_term(year, sem)
        if c1.button(f"Move to next term: {nxt_year}, Semester {nxt_sem}", icon=":material/skip_next:"):
            academics.set_term(nxt_year, nxt_sem, user["email"])
            refresh_missing()
            flash(f"Current term set to {nxt_year}, Semester {nxt_sem}. Set its start date, timetable and attendance sheets.")
            st.rerun()
    checks = c2.button("Check attendance sheets", icon=":material/fact_check:",
                       disabled=not any(details["attendance_sheets"].values()))
    if checks:
        check_attendance_sheets(details["attendance_sheets"])

    st.divider()
    st.markdown("**Missing-attendance check**")
    with st.form("reminder_form", border=False):
        c1, c2 = st.columns([2, 3], vertical_alignment="bottom")
        at = c1.time_input("Check every day at", value=academics.get_reminder_time(), step=timedelta(minutes=15))
        if c2.form_submit_button("Save time"):
            academics.set_reminder_time(at, user["email"])
            refresh_missing()
            flash(f"Missing attendance will be checked daily at {timetable.format_time(at)}.")
            st.rerun()
    st.caption("At this time each day, the **Missing** page lists every timetabled session from the start of the "
               "semester up to that moment that has no attendance saved.")

    if details["timetable_sheet"]:
        if st.button("Check timetable", icon=":material/calendar_month:"):
            timetable_preview(details, year)


def check_attendance_sheets(sheets: dict):
    """Open each level's sheet and list the offered courses that have no tab yet."""
    from sheets_helper import describe_sheet, find_course_tab, find_summary_tab

    courses = academics.list_courses(active_only=True)
    for level, sheet_id in sheets.items():
        level_courses = [c for c in courses if c["level"] == level]
        if not sheet_id:
            if level_courses:
                st.warning(f"**Level {level}**: no attendance sheet set, so its attendance can't be saved.")
            continue
        try:
            info = describe_sheet(sheet_id)
        except SheetError as e:
            st.error(f"**Level {level}**: {e}")
            continue
        missing = [c["code"] for c in level_courses if not find_course_tab(info["tabs"], c["code"])]
        streams = sorted({academics.group_label(c["level"], c["stream"]) for c in level_courses})
        no_summary = [g for g in streams if not find_summary_tab(info["tabs"], g)]
        notes = ([f"course tabs for {', '.join(missing)}"] if missing else []) +                 ([f"summary tabs for {', '.join(no_summary)}"] if no_summary else [])
        message = f"**Level {level}** opens *{info['title']}* ({len(info['tabs'])} tabs)."
        if notes:
            st.info(message + " Created on the first save: " + "; ".join(notes) + ".")
        else:
            st.success(message + " Every offered course has a tab.")


def timetable_preview(details: dict, academic_year: str):
    try:
        entries, warnings = timetable.read_timetable(details["timetable_sheet"], details["timetable_tabs"], force=True)
    except Exception as e:
        log.warning("Timetable check failed: %s", e)
        st.error("Could not open the timetable sheet. Check the sheet ID, and that the sheet is shared with "
                 f"{service_account_email() or 'the app’s service account'}.")
        return
    if not entries:
        for w in warnings:
            st.warning(w)
        st.error("No classes were found in the timetable.")
        return

    courses = {c["code"]: c for c in academics.list_courses()}
    by_initials = academics.courses_by_initials(academic_year)
    names = academics.staff_initials()
    rows, problems = [], 0
    for e in entries:
        candidates, reason = timetable.resolve(e, courses, by_initials)
        problems += not candidates
        rows.append({
            "Day": timetable.DAYS[e.day], "Start": timetable.format_time(e.start_time), "Timetable": e.label,
            "Lecturer": names.get(e.lecturer.upper(), "—" if not e.lecturer else f"{e.lecturer}?"),
            "Course": " / ".join(candidates) or "—",
            "Problem": reason,
        })
    if problems:
        st.warning(f"Found {len(entries)} weekly classes; {problems} can't be matched to a course yet, so they "
                   "won't be checked. Give staff their timetable initials (Staff tab) and assign them to courses "
                   f"for {academic_year} (Course lecturers tab).")
    else:
        st.success(f"Found {len(entries)} weekly classes, all matched to courses.")
    with st.expander(f"Other notes ({len(warnings)})") if warnings else st.container():
        for w in warnings:
            st.caption(w)
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                 column_config={"Day": st.column_config.TextColumn(width="small"),
                                "Start": st.column_config.TextColumn(width="small")})


def courses_tab():
    groups = academics.course_groups()
    st.markdown("Course codes end in the stream letter and the credits, e.g. **CSC101S3** is Level 1, stream S, 3 credits. "
                "Untick **Offered** to hide a course from the scan form without deleting it.")
    group = st.segmented_control("Level", ["All"] + groups, default="All", key="course_group") or "All"
    courses = [c for c in academics.list_courses()
               if group == "All" or academics.group_label(c["level"], c["stream"]) == group]
    original = pd.DataFrame(courses, columns=["id", "code", "title", "level", "stream", "credits", "is_active"])
    default_level = int(group[0]) if group != "All" else None
    default_stream = group[1] if group != "All" else None
    edited = st.data_editor(
        original, key=f"courses_editor_{group}", hide_index=True, width="stretch", num_rows="dynamic",
        column_config={
            "id": None,
            "code": st.column_config.TextColumn("Code", required=True, max_chars=16, width="small"),
            "title": st.column_config.TextColumn("Title", required=True, width="large"),
            "level": st.column_config.SelectboxColumn("Level", options=[1, 2, 3, 4], required=True,
                                                      default=default_level, width="small"),
            "stream": st.column_config.SelectboxColumn("Stream", options=list(academics.STREAMS), required=True,
                                                       default=default_stream, width="small"),
            "credits": st.column_config.NumberColumn("Credits", min_value=0, max_value=12, step=1, default=0, width="small"),
            "is_active": st.column_config.CheckboxColumn("Offered", default=True, width="small"),
        },
    )
    st.caption("Add a course with the + row at the bottom of the table; delete by selecting rows and pressing the bin icon. "
               "Changes are kept only when you click Save.")
    if st.button("Save courses", type="primary", key="save_courses"):
        rows, deleted = _editor_changes(original, edited)
        _save_with_feedback(academics.save_courses, rows, deleted, "courses")


def staff_tab():
    st.markdown("Academic staff who can be assigned to courses. **Initials** are how the person appears in the "
                "timetable. Untick **Current** for someone who has left, so they're no longer offered for new assignments.")
    staff = academics.list_staff()
    original = pd.DataFrame(staff, columns=["id", "title", "name", "short_code", "designation", "category", "email",
                                            "is_active"])
    edited = st.data_editor(
        original, key="staff_editor", hide_index=True, width="stretch", num_rows="dynamic",
        column_config={
            "id": None,
            "title": st.column_config.SelectboxColumn(
                "Title", options=["Prof.", "Dr.", "Dr. (Mrs.)", "Dr. (Ms.)", "Mr.", "Mrs.", "Ms.", "Miss"], width="small"),
            "name": st.column_config.TextColumn("Name", required=True),
            "short_code": st.column_config.TextColumn(
                "Initials", max_chars=8, width="small",
                help="As written in the timetable, e.g. AR, EYAC, SSh. Used to match timetable classes to courses."),
            "designation": st.column_config.TextColumn("Designation", width="large"),
            "category": st.column_config.SelectboxColumn("Category", options=academics.seed_data.STAFF_CATEGORIES,
                                                         required=True, default="Lecturer"),
            "email": st.column_config.TextColumn("Email"),
            "is_active": st.column_config.CheckboxColumn("Current", default=True, width="small"),
        },
    )
    st.caption("Add a person with the + row at the bottom of the table; delete by selecting rows and pressing the bin icon. "
               "Changes are kept only when you click Save.")
    if st.button("Save staff", type="primary", key="save_staff"):
        rows, deleted = _editor_changes(original, edited)
        _save_with_feedback(academics.save_staff, rows, deleted, "staff")


def lecturers_tab():
    user = current_user()
    term_year, _ = academics.get_term()
    years = sorted({y for y in [term_year, *academics.assignment_years()] if y}, reverse=True)
    if term_year:
        nxt = academics.next_term(term_year, "2")[0]
        years = sorted(set(years) | {nxt}, reverse=True)
    if not years:
        st.info("Set the current academic year in the **Academic term** tab first.")
        return

    st.markdown("Who teaches each course in an academic year. A course can have more than one lecturer.")
    c1, c2 = st.columns([2, 3])
    year = c1.selectbox("Academic year", years, index=years.index(term_year) if term_year in years else 0)
    groups = academics.course_groups()
    group = c2.segmented_control("Level", ["All"] + groups, default="All", key="lect_group") or "All"

    courses = [c for c in academics.list_courses()
               if group == "All" or academics.group_label(c["level"], c["stream"]) == group]
    assigned = academics.lecturers_by_course(year)
    st.dataframe(
        pd.DataFrame([
            {"Code": c["code"], "Title": c["title"],
             "Lecturers": ", ".join(m["name"] for m in assigned.get(c["id"], [])) or "—",
             "Offered": "Yes" if c["is_active"] else "No"}
            for c in courses
        ]),
        hide_index=True, width="stretch", height=min(400, 38 + 35 * max(len(courses), 1)),
        column_config={"Code": st.column_config.TextColumn(width="small"),
                       "Offered": st.column_config.TextColumn(width="small")},
    )

    st.markdown("**Assign lecturers**")
    if not courses:
        return
    staff = academics.list_staff()
    staff_by_id = {m["id"]: m for m in staff}
    course = st.selectbox("Course", courses, format_func=course_label, key="assign_course")
    current_ids = [m["id"] for m in assigned.get(course["id"], [])]
    options = [m["id"] for m in staff if m["is_active"] or m["id"] in current_ids]
    with st.form(f"assign_{course['id']}_{year}", border=False):
        chosen = st.multiselect(f"Lecturers for {course['code']} in {year}", options, default=current_ids,
                                format_func=lambda i: staff_by_id[i]["display_name"], placeholder="Choose staff")
        st.caption("Add people from the list; remove someone with the × on their name, then save.")
        if st.form_submit_button("Save lecturers", type="primary"):
            try:
                academics.set_course_lecturers(course["id"], year, chosen, user["email"])
            except academics.SetupError as e:
                st.error(str(e))
            else:
                refresh_missing()
                flash(f"Lecturers saved for {course['code']} ({year}).")
                st.rerun()

    others = [y for y in academics.assignment_years() if y != year]
    if others:
        st.markdown("**Copy from another year**")
        c1, c2 = st.columns([2, 3], vertical_alignment="bottom")
        source = c1.selectbox("Copy all lecturers from", others, key="copy_from")
        if c2.button(f"Copy {source} into {year}"):
            n = academics.copy_lecturers(source, year, user["email"])
            refresh_missing()
            flash(f"Copied {n} assignment(s) from {source} to {year}.")
            st.rerun()
        st.caption("Copying adds to what's already assigned; it never removes anyone.")


def setup_page():
    page_title("Setup", "Academic term, courses, staff, and who teaches each course.")
    if "setup_error" in st.session_state:
        st.error(st.session_state.pop("setup_error"))
    # The open tab is kept in the URL, e.g. /setup?tab=Courses
    term, courses, staff, lecturers, general = st.tabs(
        ["Academic term", "Courses", "Staff", "Course lecturers", "General"],
        key="tab", bind="query-params", on_change="rerun")
    with term:
        term_tab()
    with courses:
        courses_tab()
    with staff:
        staff_tab()
    with lecturers:
        lecturers_tab()
    with general:
        general_tab()


def general_tab():
    user = current_user()
    current = academics.get_general_settings()
    with st.form("general_form", border=False):
        department = st.text_input("Department name", value=current["department"],
                                   help='Shown as "Department of …" in the app, and in new summary tabs of the sheets.')
        low = st.number_input("Low attendance threshold (%)", min_value=1, max_value=100, step=1,
                              value=current["low_attendance"],
                              help="Students at or below this percentage are highlighted in tabs the app creates "
                                   "from now on. Tabs that already exist keep their rule.")
        st.markdown("**Stream names**")
        cols = st.columns(len(academics.STREAMS))
        names = {k: col.text_input(f"Stream {k}", value=current["stream_names"][k])
                 for k, col in zip(academics.STREAMS, cols)}

        st.markdown("**Absences in the attendance sheets**")
        styles = list(academics.ABSENT_STYLES)
        absent_style = st.radio("How to mark an absence (Ab)", styles, index=styles.index(current["absent_style"]),
                                format_func=academics.ABSENT_STYLES.get, horizontal=True,
                                help="Applied to the cells the app writes from now on. Cells already in the "
                                     "sheets keep their colour until that session is saved again.")
        c1, c2, _ = st.columns([1, 1, 2])
        absent_fill = c1.color_picker("Highlight colour", value=current["absent_fill"],
                                      help="Used with “Highlight the cell” or “Both”.")
        absent_font = c2.color_picker("Font colour", value=current["absent_font"],
                                      help="Used with “Change the font colour” or “Both”.")
        if st.form_submit_button("Save settings", type="primary"):
            try:
                academics.save_general_settings(department, low, names, user["email"], absent_style=absent_style,
                                                absent_fill=absent_fill, absent_font=absent_font)
                flash("Settings saved.")
                st.rerun()
            except academics.SetupError as e:
                st.error(str(e))


# ---------------------------------------------------------------- Users

@st.dialog("One-time password")
def show_password_dialog(email: str, password: str):
    st.write(f"Give this password to **{email}**. It will not be shown again.")
    st.code(password, language=None)
    st.caption("They will choose their own password the first time they sign in.")
    if st.button("Done", type="primary", width="stretch"):
        st.rerun()


@st.dialog("Disable user")
def confirm_disable_dialog(target: dict):
    user = current_user()
    st.write(f"Disable **{target['email']}**? They will be signed out and unable to sign in until re-enabled. "
             "Their saved attendance and activity are kept.")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Cancel"):
            st.rerun()
        if st.button("Disable", type="primary"):
            try:
                auth.set_active(target["id"], False, user["id"], user["email"])
                flash(f"Disabled {target['email']}.")
            except auth.AuthError as e:
                flash(str(e))
            st.rerun()


def user_status(u: dict) -> str:
    if not u["is_active"]:
        return "Disabled"
    if u["locked"]:
        return "Locked (too many attempts)"
    if u["must_change"]:
        return "Awaiting first sign-in"
    return "Active"


def users_page():
    user = current_user()
    page_title("Users", "People who can sign in. New users receive a one-time password to give them.")

    with st.form("add_user_form", clear_on_submit=True):
        c1, c2, c3, c4 = st.columns([4, 3, 2, 2], vertical_alignment="bottom")
        email = c1.text_input("Email address", placeholder="name@univ.jfn.ac.lk")
        name = c2.text_input("Name", placeholder="Optional")
        role = c3.selectbox("Role", ["admin", "user"], format_func=auth.ROLE_LABELS.get)
        submitted = c4.form_submit_button("Add user", type="primary", width="stretch")
    if submitted:
        try:
            password = auth.add_user(email, name, role, user["email"])
            show_password_dialog(auth.normalize_email(email), password)
        except auth.AuthError as e:
            st.error(str(e))

    users = auth.list_users()
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Email": u["email"],
                    "Name": u["name"],
                    "Role": auth.ROLE_LABELS[u["role"]],
                    "Status": user_status(u),
                    "Last sign-in": fmt_time(u["last_login_at"]),
                }
                for u in users
            ]
        ),
        hide_index=True,
        width="stretch",
        column_config={
            "Email": st.column_config.TextColumn(width="medium"),
            "Role": st.column_config.TextColumn(width="small"),
            "Status": st.column_config.TextColumn(width="medium"),
        },
    )

    st.markdown("**Manage a user**")
    by_email = {u["email"]: u for u in users}
    c1, c2, c3, c4 = st.columns([4, 2, 2, 2], vertical_alignment="bottom")
    target = by_email[c1.selectbox("User", list(by_email), label_visibility="collapsed")]
    is_self = target["id"] == user["id"]

    if c2.button("Reset password", width="stretch", disabled=not target["is_active"]):
        show_password_dialog(target["email"], auth.reset_password(target["id"], user["email"]))

    new_role = "user" if target["role"] == "admin" else "admin"
    if c3.button(f"Make {auth.ROLE_LABELS[new_role].lower()}", width="stretch", disabled=is_self):
        try:
            auth.set_role(target["id"], new_role, user["id"], user["email"])
            flash(f"{target['email']} is now {'an admin' if new_role == 'admin' else 'not an admin'}.")
            st.rerun()
        except auth.AuthError as e:
            st.error(str(e))

    if target["is_active"]:
        if c4.button("Disable", width="stretch", disabled=is_self):
            confirm_disable_dialog(target)
    elif c4.button("Enable", width="stretch"):
        auth.set_active(target["id"], True, user["id"], user["email"])
        flash(f"Enabled {target['email']}.")
        st.rerun()
    if is_self:
        st.caption("You can't change your own role or disable your own account.")


# ---------------------------------------------------------------- Activity

def activity_page():
    page_title("Activity", "Sign-ins, account changes and saved attendance, newest first.")
    labels = {"All activity": None} | {label: key for key, label in audit.ACTION_LABELS.items()}
    c1, c2, _ = st.columns([3, 3, 2])
    action = labels[c1.selectbox("Show", list(labels))]
    actor = c2.text_input("By (email)", placeholder="Anyone").strip().lower() or None

    events = audit.recent_events(limit=500, action=action, actor=actor)
    if not events:
        st.info("No activity matches these filters.")
        return
    table = pd.DataFrame(
        [
            {"When": fmt_time(e["time"]), "Who": e["actor"], "What": e["action"], "Subject": e["target"], "Details": e["details"]}
            for e in events
        ]
    )
    st.dataframe(table, hide_index=True, width="stretch")
    st.download_button(
        "Download CSV", table.to_csv(index=False).encode("utf-8"),
        file_name="activity_log.csv", mime="text/csv", icon=":material/download:",
    )


# ---------------------------------------------------------------- Change password

def change_password_page():
    page_title("Change password")
    with st.container(key="narrow"):
        if password_form("change_password", ask_current=True):
            flash("Password changed.")
            st.switch_page(PAGES["scan"])


# ---------------------------------------------------------------- Main

def scan_page():
    if "attendance_records" in st.session_state:
        review_page()
        return
    unmatched_notice()
    mode = st.session_state.get("scan_mode")
    if mode == "timetable":
        timetable_scan()
    elif mode == "manual":
        scan_form()
    else:
        scan_mode_chooser()


def missing_route():
    missing_page(cached_missing_report())


# Every page has its own address: /, /history, /missing, /setup, /users, /activity, /password.
PAGES = {
    "scan": st.Page(scan_page, title="Scan", url_path="scan", default=True),
    "history": st.Page(history_page, title="History", url_path="history"),
    "missing": st.Page(missing_route, title="Missing", url_path="missing"),
    "setup": st.Page(setup_page, title="Setup", url_path="setup"),
    "users": st.Page(users_page, title="Users", url_path="users"),
    "activity": st.Page(activity_page, title="Activity", url_path="activity"),
    "password": st.Page(change_password_page, title="Change password", url_path="password"),
}
ADMIN_PAGES = ("history", "missing", "setup", "users", "activity")


def main():
    user = st.session_state.get("user")
    if not user:
        # Keep the requested address, so the page opens after signing in.
        st.navigation(list(PAGES.values()), position="hidden")
        login_page()
        return

    # Sign out after a period of inactivity.
    now = time.time()
    if now - st.session_state.get("last_seen", now) > SESSION_TIMEOUT_MINUTES * 60:
        logout("You were signed out after a period of inactivity.")
        st.rerun()
    st.session_state.last_seen = now

    # Pick up role changes, and sign out users who were disabled meanwhile.
    fresh = auth.refresh_session_user(user["id"])
    if fresh is None:
        logout("Your account is no longer active.")
        st.rerun()
    user = st.session_state.user = fresh

    allowed = [page for slug, page in PAGES.items() if user["role"] == "admin" or slug not in ADMIN_PAGES]
    current = st.navigation(allowed, position="hidden")

    if user["must_change"]:
        first_password_page()
        return

    report = cached_missing_report() if user["role"] == "admin" else None
    topbar(user, current, len(report["missing"]) if report else 0)

    if "flash" in st.session_state:
        st.toast(st.session_state.pop("flash"), icon=":material/check_circle:")

    current.run()

main()
