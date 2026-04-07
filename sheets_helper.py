import gspread
from google.oauth2.service_account import Credentials
import os

# Scopes required for Google Sheets API
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive"
]

# The ID of your main Google Sheet (from the URL)
# Example: https://docs.google.com/spreadsheets/d/YOUR_SHEET_ID_HERE/edit
GOOGLE_SHEET_ID = os.environ.get("GOOGLE_SHEET_ID", "YOUR_SHEET_ID") 

def get_google_client():
    """Authenticates and returns the gspread client."""
    creds_file = "service_account.json"
    if not os.path.exists(creds_file):
        raise FileNotFoundError(f"Credentials file {creds_file} not found. Please create it.")
    
    creds = Credentials.from_service_account_file(creds_file, scopes=SCOPES)
    client = gspread.authorize(creds)
    return client

def update_attendance(course_code: str, date_str: str, time_str: str, day_str: str, session_type: str, attendance_records: dict) -> bool:
    """
    Updates the Google Sheet for the specific course using structured row/column matching.
    If the session column for (date, time) doesn't exist, it creates one.
    """
    client = get_google_client()
    spreadsheet = client.open_by_key(GOOGLE_SHEET_ID)
    
    try:
        # Try to find the worksheet (tab) for this course
        worksheet = spreadsheet.worksheet(course_code)
    except gspread.exceptions.WorksheetNotFound:
        # Fallback: list all worksheets and try a case-insensitive search
        all_sheets = spreadsheet.worksheets()
        for sheet in all_sheets:
            if sheet.title.lower() == course_code.lower():
                worksheet = sheet
                break
        else:
            print(f"ERROR: Worksheet '{course_code}' not found in spreadsheet.")
            return False

    # 1. Identify the session column
    # Headers are in rows 5-8. Dates are in row 6, Times in row 8.
    # A to ZZ is plenty of columns.
    try:
        headers = worksheet.get("A5:ZZ8") 
    except Exception as e:
        print(f"ERROR: Could not read headers from A5:ZZ8: {e}")
        return False
        
    session_col = -1
    # Start searching from Column H (index 7 in 0-indexed headers)
    if len(headers) >= 4:
        row6 = headers[1]
        row8 = headers[3]
        for idx in range(7, len(row6)):
            if idx < len(row8) and str(row6[idx]).strip() == date_str and str(row8[idx]).strip() == time_str:
                session_col = idx + 1 # 1-indexed for gspread
                break
    
    # 2. If session not found, create it in the next free column
    if session_col == -1:
        print(f"INFO: Session (Date: {date_str}, Time: {time_str}) not found. Creating new column.")
        if len(headers) > 1:
            row6 = headers[1]
            found_empty = False
            # Search after H
            for idx in range(7, len(row6)):
                if not str(row6[idx]).strip():
                    session_col = idx + 1
                    found_empty = True
                    break
            if not found_empty:
                session_col = len(row6) + 1
        else:
            session_col = 8
            
        print(f"INFO: Writing new session headers to column {session_col}")
        # Write headers
        worksheet.update_cell(5, session_col, f"{session_type} AR")
        worksheet.update_cell(6, session_col, date_str)
        worksheet.update_cell(7, session_col, day_str)
        worksheet.update_cell(8, session_col, time_str)

    # 3. Get Student Rows (Column B)
    # Strip whitespace from sheet values to ensure matching
    student_ids_col = [str(val).strip() for val in worksheet.col_values(2)]
    
    # Check if sheet is blank (no students from Row 9 onwards)
    if len(student_ids_col) < 9 or not any(student_ids_col[8:]):
        print("INFO: Sheet appears blank. Initializing template and student list.")
        # Optional: Initialize Basic Headers (at B1, B2, etc.)
        worksheet.update_cell(1, 2, f"Course: {course_code}")
        worksheet.update_cell(2, 2, "Semester: Semester I")
        worksheet.update_cell(3, 2, "Academic Year: 2023/2024")
        
        # Populate headers in Row 8
        worksheet.update_cell(8, 1, "S. No.")
        worksheet.update_cell(8, 2, "Reg. No.")
        worksheet.update_cell(5, 3, "Attended hours")
        worksheet.update_cell(5, 5, "Present")
        worksheet.update_cell(5, 7, "Absent")
        
        # Populate ALL scanned students from the image into Column B (starting Row 9)
        all_new_regs = sorted(list(attendance_records.keys()))
        rows_to_add = []
        for i, reg in enumerate(all_new_regs, start=1):
            # [S No., Reg No]
            rows_to_add.append([i, reg])
        
        # Write to sheet starting Row 9 using update
        # Using cell range update is more efficient
        if rows_to_add:
            worksheet.update(f"A9:B{8 + len(rows_to_add)}", rows_to_add)
            # Refresh our local student_ids_col to match the newly populated sheet
            student_ids_col = ["" for _ in range(8)] + all_new_regs
            print(f"INFO: Populated {len(rows_to_add)} students from image.")

    # 4. Prepare updates
    updates = []
    matched_count = 0
    for reg_no, status in attendance_records.items():
        reg_no_clean = str(reg_no).strip()
        try:
            # Re-check index in the (now potentially populated) list
            student_row = student_ids_col.index(reg_no_clean) + 1
            updates.append({
                'range': gspread.utils.rowcol_to_a1(student_row, session_col),
                'values': [[status]]
            })
            matched_count += 1
        except ValueError:
            print(f"WARNING: Student Reg No. '{reg_no_clean}' not found in Column B.")
            continue

    print(f"INFO: Matched {matched_count} out of {len(attendance_records)} students.")

    if updates:
        worksheet.batch_update(updates)
        return True
        
    print("ERROR: No student records were matched, so no updates were made.")
    return False
