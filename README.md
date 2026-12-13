# DCS Attendance Scanner

A web app for the Department of Computer Science. Staff photograph or scan (PDF) a signed paper attendance sheet, Google Gemini reads it, staff check the result, and the app writes it to the level's attendance Google Sheet for that semester.

User accounts, an activity log and a one-line summary of each saved session are kept in a database (PostgreSQL in production).

## How it works

1. Sign in with your email and password.
2. The academic year and semester are already filled in (an admin sets the current term). Choose the course: the app shows its title, level and lecturers. Enter the session type (Theory or Practical), date, start time, number of hours and who took the class, then upload photos (JPG, PNG, WebP) or PDF scans of the signed sheet. A large class's sheet can run to several pages: add one photo per page (up to 10 files), and they are read together as one sheet. Every page of a PDF is read; keep PDFs under 18 MB in total.
3. Gemini (`gemini-3.5-flash` by default) reads each row and returns each registration number (for example `2024/CSC/001`) as `P` (present) or `Ab` (absent).
4. Check the result next to the photos (or open the PDFs) and correct any status.
5. Click **Save to Google Sheet**. The app:
   - opens the attendance sheet of the course's level for that academic year and semester (see [Attendance sheets](#attendance-sheets)),
   - opens the course's tab, or creates it,
   - finds the columns for this session by date and time (one per hour), or adds them in date order,
   - writes each student's status in the row with their registration number,
   - adds the course to the level's summary tab if it isn't there yet,
   - lists any registration numbers it could not find in the tab, so you can fix them,
   - records a summary (course, date, counts, who saved it) in the database, which appears under **History**. Each student's status is kept only in the Google Sheet.

If the same course, date and time was saved before, the app warns you before you overwrite it.

## Pages

| Page | Who | What |
|------|-----|------|
| Scan | Everyone | Scan, review and save a sheet |
| Missing | Admins | Timetabled sessions with no attendance saved yet. The nav shows the count |
| Setup | Admins | Current academic year and semester; courses by level and stream; staff; which lecturers teach each course in each academic year; general settings (department name, low-attendance threshold, stream names) |
| History | Admins | Saved sessions, filtered by course and date, with present/absent counts and CSV download. Admins can show only their own or everyone's |
| Users | Admins | Add users, reset passwords, change roles, disable and enable accounts |
| Activity | Admins | Sign-ins, failed sign-ins, account changes and saved attendance, with CSV download |

Each page has its own address, so links and the browser's Back and Forward buttons work: `/` (Scan), `/history`, `/missing`, `/setup`, `/users`, `/activity` and `/password`. The open Setup tab is kept in the address too, e.g. `/setup?tab=Courses`. Opening an address in a new tab asks you to sign in first, then shows that page.

## Academic setup

Admins manage this on the **Setup** page.

- **Academic term:** enter the academic year as `20xx/20yy`, the semester (1 or 2), the semester start date (and optionally end date), and the ID of that semester's timetable Google Sheet. Every scan form is filled in with it until an admin changes it. **Move to next term** goes from Semester 1 to 2, or from Semester 2 to Semester 1 of the next year. Staff can still change the year or semester on a single scan, for example to enter a late sheet.
- **Attendance sheets:** in the same form, the Google Sheet of each level (1 to 4) for that academic year and semester. See [Attendance sheets](#attendance-sheets).
- **Courses:** grouped by level and stream (1S, 1G, 2S, ... 4M, 4X). Edit any cell, add a row, or delete rows, then click **Save courses**. Untick **Offered** to hide a course from the scan form without deleting it.
- **Staff:** names, titles, designations and emails. Untick **Current** for someone who has left, so they're no longer offered for new assignments.
- **Course lecturers:** pick the academic year and a course, then choose its lecturers. A course can have several. Assignments are kept per academic year, so past years stay correct. **Copy from another year** fills a new year with last year's assignments to edit from.
- **General:** the department name (shown in the app and in new summary tabs), the low-attendance threshold (80% by default; students at or below it are highlighted in tabs the app creates) and the name of each stream. All of these are stored in the database; nothing needs a code change.

On first start the database is loaded with the latest syllabus for each level and the academic staff (up to and including visiting lecturers), from the department website. The list and its sources are in [`seed_data.py`](seed_data.py). After that, the database is the source of truth: changes on the website are not picked up automatically.

| Stream | Source |
|--------|--------|
| S | [Direct intake](https://csc.jfn.ac.lk/courses-direct-intake/): 1S (from 2016/2017), 2S (2017/2018), 3S (2018/2019), 4S (2019/2020) |
| G, M | [Physical Science](https://csc.jfn.ac.lk/courses-physical-science/): 1G, 2G (2016/2017), 3G, 3M (2018/2019), 4M (2019/2020) |
| X | [Level 4X](https://csc.jfn.ac.lk/courses-level-4x/) (2019/2020) |

## Attendance sheets

Each level has its own Google Sheet for every academic year and semester, e.g. *Level 2 Attendance 2023/2024 Second Semester*. Both streams of a level (2G and 2S) use the level's sheet, each with its own summary tab.

On **Setup → Academic term**, enter the **Level 1** to **Level 4 sheet ID** (or link) together with the academic year and semester, then **Save term**. Share each sheet with the service account's email address as **Editor**. **Check attendance sheets** opens each one and lists the courses that don't have a tab yet. To set sheets for another term (for example to enter a late sheet), enter that year and semester in the same form.

When attendance is saved, the app picks the sheet from the course's level (e.g. `CSC203S2` → Level 2) and the academic year and semester on the scan form. If that level has no sheet for the term, the scan form says so and nothing is saved.

Each sheet follows the department's layout:

**Course tab**, named by course code. A note may follow the code: `CSC202S2 (P)`, `CSC211S2 (I & II)`. If a course has both `CSC202S2` and `CSC202S2 (P)`, practicals go to the `(P)` tab.

| Row | Columns A-G | From column H, one column per hour |
|-----|-------------|------------------------------------|
| 1 | `Course:   CSC203S2 - Operating Systems`, Total hours taken, Total No. of students | |
| 2 | `Semester: Semester II`, total hours, number of students | Theory or Practical |
| 3 | `Academic Year : 2023/2024` | Lecturer initials |
| 4 | S. No., Reg. No., Attended hours, %, Present, Excuse, Absent | Date |
| 5 | P & E, P, E, Ab | Day |
| 6 | | Time |
| 7+ | One row per student: number, registration number, counts and % | `P`, `E` or `Ab` |

A two-hour lecture at 9:00 takes two columns (9:00 and 10:00) with the same statuses. A session dated before others already in the tab is inserted in date order. Saving the same date and time again overwrites that column.

If the course has no tab, the app creates one in this layout, with the students on the scanned sheet. Students are matched on column B; registration numbers not in the tab are listed after saving.

**Summary tab** per level and stream, e.g. `2S _Summary`: department, academic year, level and semester in rows 1-4; No., Reg.No, Index No and Name of the Student in row 6; then a column per course with each student's attendance %. The app adds a course's column the first time it saves to that course. If the summary tab doesn't exist, it creates one with the registration numbers (fill in index numbers and names yourself). Percentages below 80% are highlighted.

## Missing attendance

Each semester's timetable is read from its Google Sheet. Enter the sheet's **ID** with the term on **Setup → Academic term** (the part of the link between `/d/` and `/edit`; pasting the whole link also works). Keep editing that same sheet during the semester: the app reads it again every 10 minutes. Share it with the service account's email address (shown in the help next to the field); **Viewer** is enough.

At a set time each day (**Check every day at**, default 5:00 PM), the **Missing** page lists every timetabled class from the semester start date up to that moment that has no attendance saved. Until that time, it shows the list as of the previous day's check. Nothing is emailed; admins see the count in the top bar.

- A class counts as recorded when attendance is saved on that date for one of its courses. The start time doesn't have to match exactly. For a joint class such as `1G & 1S · AR`, attendance saved under either course counts.
- The list is grouped by day, most recent first. Each session has **Scan**, which opens the timetable scan for that day, and **Delete**, for a class that was cancelled or moved. A day with several sessions also has **Delete all for this day**.
- A session leaves the list by itself once its attendance is saved.
- **Mark a holiday or day without classes:** for holidays and closures; every class that day is skipped.
- Deletions and days without classes can be undone under **Deleted sessions and days without classes**. Every change is in the Activity log.
- Department activity slots (e.g. `DCS Activities`, or `DCS` as the lecturer) and breaks are not classes, so they are never listed.

### How the timetable is read

The app reads the department's timetable grid as it is:

| Part | Example | How it's read |
|------|---------|---------------|
| Day headings | `Monday` merged over three columns | Each day's columns: group, lecturer, venue |
| Time column | `08.00 - 08.55`, merged down several rows | Every row in the merged block belongs to that slot |
| Group | `1S`, `1G & 1S`, `3S/3M`, `2 S (T)`, `4X(P)` | Level and stream; `(P)` practical, `(T)` theory |
| Lecturer | `AR`, `EYAC`, `SSh`, `STJ (Emer)` | Timetable initials; a note in brackets picks a course by its title |
| Venue | `CSL 1 & 2` | Not used |
| Breaks | `LUNCH BREAK`, `Interval` | Skipped without a warning |
| Activities | `DCS Activities`, lecturer `DCS` | Skipped: not a class |

The timetable has no course codes, so a class is matched to a course through the lecturer: the course of the class's group (or groups) that the lecturer with those **initials** teaches that year. For this to work:

1. Every lecturer in the timetable has their **Initials** on **Setup → Staff**. The initials that are certain were filled in at first start; add the rest, including on-contract staff who aren't on the list yet.
2. Each course has its lecturers on **Setup → Course lecturers** for the academic year.

If a lecturer teaches several courses for the same group, any of them counts, unless a note narrows it down (`STJ (Emer)` → *Emerging Trends in Computer Science*). A cell that contains a course code (`CSC101S3`) is used directly.

A class shared by several groups (`3G & 3S`) is scanned with one sheet per group: on the Scan page, choose each group's course and add the sheet that group signed. Each sheet is saved in its own course's tab, and a missing tab is created from that sheet's students, so this works the first time too. If both groups had the same course, choose it for each; their sheets are saved together.

The same group and lecturer in consecutive slots is one class (a two- or three-hour lecture or practical), counted at its first slot.

Use **Check timetable** after setting the sheet: it lists each weekly class with the course it was matched to, or why it couldn't be matched. Classes that can't be matched aren't checked, and are listed on the Missing page under **Timetable entries not checked**.

Because the sheet changes during the semester, the app stores a copy of the timetable each time it changes. Each past day is checked against the timetable as it was then, so later edits don't create or remove past gaps. The first copy read also covers the weeks before it.

## Accounts and security

- **Adding users:** an admin enters an email address, an optional name and a role (`Admin` or `Not admin`). Not-admin users see only the Scan page. The app shows a one-time password **once**; give it to the person yourself (the app does not send email). They must choose their own password at first sign-in.
- **Passwords:** at least 10 characters, mixing letters with numbers or symbols. Stored only as salted PBKDF2-SHA256 hashes (600,000 iterations), never as text.
- **Lockout:** after 5 wrong passwords in a row an account is locked for 15 minutes. An admin can unlock it at once with **Reset password**.
- **Disabling:** accounts are disabled, not deleted, so history and the activity log stay complete. A disabled user is signed out on their next click.
- **Safeguards:** you can't disable yourself or change your own role, and the last active admin can't be disabled or demoted.
- **Sessions:** signing in lasts for the browser tab. You are signed out after 60 minutes without activity (`SESSION_TIMEOUT_MINUTES`). Refreshing the page also signs you out.
- **First admin:** when the database has no admin, the app creates one from `ADMIN_EMAIL` and `ADMIN_PASSWORD`. That admin must choose a new password at first sign-in; after that you can remove both settings. If every admin is locked out, see [Command-line administration](#command-line-administration).

## Project structure

| File | Purpose |
|------|---------|
| `app.py` | Streamlit UI: sign-in, scanning, review, history, users, activity |
| `auth.py` | Accounts: password hashing and policy, lockout, roles, one-time passwords |
| `audit.py` | Activity log and saved-attendance history |
| `academics.py` | Academic term, courses, staff and course lecturers |
| `seed_data.py` | Courses and staff loaded on first start |
| `timetable.py` | Reads the timetable grid, matches classes to courses, finds missing attendance |
| `db.py` | Database connection and tables (SQLAlchemy) |
| `manage.py` | Command-line administration for whoever runs the server |
| `vision_helper.py` | Sends the photos or PDFs to Gemini and parses the result |
| `sheets_helper.py` | Writes attendance to the Google Sheet |
| `config.py` | Settings from `.streamlit/secrets.toml`, environment variables or `.env` |
| `theme.py`, `.streamlit/config.toml` | Look and feel, based on the department website |
| `Dockerfile`, `docker-compose.yml` | Running the app and PostgreSQL on a server |

## Settings

Set these in `.env` (see [`.env.example`](.env.example)) or in `.streamlit/secrets.toml`.

| Setting | Required | Description |
|---------|----------|-------------|
| `DATABASE_URL` | In production | PostgreSQL URL, e.g. `postgresql://user:password@host:5432/attendance`. Without it the app uses `data/attendance.db` (SQLite), which is for development only |
| `GEMINI_API_KEY` | Yes | [Google Gemini API key](https://aistudio.google.com/app/apikey) |
| `GEMINI_MODEL` | No | Gemini model that reads the sheets (default `gemini-3.5-flash`). Change it if Google retires that model. |
| `GOOGLE_SHEET_ID` | No | Only for `manage.py import-sheet-users` (accounts from older versions). Attendance sheets are set per level and semester on **Setup** |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | One of these two | Path to the service account JSON key (default `service_account.json`) |
| `[gcp_service_account]` | | The same key as a section of `secrets.toml` |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | First start only | Create the first admin |
| `ADMIN_RESET` | Recovery only | `true` resets `ADMIN_EMAIL`'s password to `ADMIN_PASSWORD` (and unlocks it) at the next start. Remove it after signing in |
| `TIMEZONE` | No | Time zone for displayed times (default `Asia/Colombo`) |
| `SESSION_TIMEOUT_MINUTES` | No | Inactivity sign-out (default `60`) |
| `LOG_LEVEL` | No | `INFO` by default |

The Google service account needs the **Google Sheets API** and **Google Drive API** enabled, and each attendance sheet must be shared with its email address (`...@...iam.gserviceaccount.com`) as **Editor**.

Never commit `.env`, `service_account.json` or `.streamlit/secrets.toml`; Git ignores them.

## Running locally (development)

```bash
python -m venv venv
venv\Scripts\activate          # Windows
source venv/bin/activate       # macOS / Linux
pip install -r requirements.txt
cp .env.example .env           # then fill it in; leave DATABASE_URL empty to use SQLite
streamlit run app.py
```

Open http://localhost:8501 and sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`.

## Deploying on a department server (recommended)

On a Linux server with Docker:

```bash
git clone https://github.com/Varsha-Jeyaraj/DCS-Attendance-Scanner.git
cd DCS-Attendance-Scanner
cp .env.example .env            # fill in; set a strong POSTGRES_PASSWORD
cp /path/to/key.json service_account.json
docker compose up -d --build
```

This starts PostgreSQL (data kept in the `pgdata` volume) and the app on `127.0.0.1:8501`. `DATABASE_URL` is set by `docker-compose.yml`, so leave it out of `.env`.

Put a reverse proxy with HTTPS in front of it (nginx, Caddy, or the university's existing web server), for example with Caddy:

```
attendance.csc.jfn.ac.lk {
    reverse_proxy 127.0.0.1:8501
}
```

Streamlit uses WebSockets; if you use nginx, forward the `Upgrade` and `Connection` headers.

**Updating:** `git pull && docker compose up -d --build`. New tables, and new columns in existing tables, are added automatically on start.

**Backups:** back up the database regularly, for example nightly from cron:

```bash
docker compose exec -T db pg_dump -U attendance attendance | gzip > /backups/attendance-$(date +%F).sql.gz
```

### Other hosting

The app runs anywhere that runs a long-lived Python process. On Streamlit Community Cloud, the file system is wiped on every restart, so you **must** set `DATABASE_URL` to an external PostgreSQL database (for example the university's, or a hosted one such as Neon or Supabase); SQLite would lose all accounts. Vercel and other serverless platforms are not suitable.

## Command-line administration

Run these on the server (with Docker: `docker compose exec app python manage.py ...`):

```bash
python manage.py init-db                       # create the tables
python manage.py create-admin name@univ.jfn.ac.lk   # new admin, or restore an existing account as admin
python manage.py reset-password name@univ.jfn.ac.lk # new one-time password, also unlocks
python manage.py list-users
python manage.py import-sheet-users            # copy accounts from the old _users tab
```

### Moving from the earlier version

Earlier versions stored accounts in a `_users` tab of the Google Sheet. Run `python manage.py import-sheet-users` once: users keep their current passwords. When everyone can sign in, delete the `_users` tab.

## Google Sheet layout

Each course has its own tab named after the course code, for example `CSC101S3`.

| Row / column | Contents |
|--------------|----------|
| Rows 5–8, from column H | One column per session |
| Row 5 | Session type, for example `Theory AR` |
| Row 6 | Date (`DD/MM/YYYY`) |
| Row 7 | Day (`Mon`, `Tue`, ...) |
| Row 8 | Time (for example `4:00 PM`) |
| Column A, from row 9 | Serial number |
| Column B, from row 9 | Registration number |
| B1–B3 (new tabs only) | Course code and title, semester, academic year |

If a course tab exists but has no students yet, the app adds the basic headers and fills column B with the registration numbers from the scanned sheet. The app does not create course tabs: add one for each course, named as staff will type the course code.

## Troubleshooting

| Problem | What to check |
|---------|---------------|
| "The app could not connect to its database" | `DATABASE_URL` is correct and the database server is reachable |
| First admin can't sign in | `ADMIN_EMAIL` and `ADMIN_PASSWORD` were set the **first** time the app started with this database. If not, run `python manage.py create-admin`, or on Streamlit Cloud add `ADMIN_RESET = true` to Secrets, reboot, sign in, then remove it |
| "Too many failed attempts" | Wait 15 minutes, or an admin clicks **Reset password** |
| "There is no tab named ..." | The course tab exists in the sheet and is spelled like the course code |
| Some students listed as not found | Their registration numbers are in column B of the course tab, written exactly as on the paper sheet |
| "Google credentials not found" | `service_account.json` exists (or `GOOGLE_SERVICE_ACCOUNT_FILE` points to it), or `[gcp_service_account]` is in secrets |
| Errors with no detail in the browser | The server log (`docker compose logs app`) has the full error |

Always check the extracted records against the sheet before saving. Handwriting and photo quality affect how accurately Gemini reads the sheet.
