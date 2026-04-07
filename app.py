import streamlit as st
from dotenv import load_dotenv
load_dotenv()
from PIL import Image
import os
from sheets_helper import update_attendance
from vision_helper import analyze_attendance_sheet

st.set_page_config(page_title="Attendance Scanner", layout="centered")

st.title("📝 Attendance Scanner")
st.write("Upload a signed attendance sheet, and we'll automatically mark attendance in your Google Sheet.")

# Form inputs
with st.form("attendance_form"):
    col1, col2 = st.columns(2)
    course_code = col1.text_input("Course Code (e.g., CSC101S3)")
    date_val = col2.date_input("Date")
    
    col3, col4 = st.columns(2)
    time_val = col3.time_input("Time")
    session_type = col4.selectbox("Session Type", ["Theory", "Practical"])
    
    uploaded_file = st.file_uploader("Upload Attendance Sheet", type=["jpg", "jpeg", "png", "webp"])
    
    submitted = st.form_submit_button("Scan and Analyze")

# 1. Scan and Analyze logic
if submitted:
    if not course_code:
        st.error("Please enter a course code.")
    elif not uploaded_file:
        st.error("Please upload an attendance sheet.")
    else:
        if not os.environ.get("GEMINI_API_KEY"):
            st.error("Please set the GEMINI_API_KEY environment variable.")
            st.stop()
            
        with st.spinner("Analyzing image..."):
            try:
                image = Image.open(uploaded_file)
                attendance_records = analyze_attendance_sheet(image)
                
                if not attendance_records:
                    st.warning("No attendance records detected or failed to parse image.")
                else:
                    # Store in session state for verification
                    st.session_state.attendance_records = attendance_records
                    st.session_state.form_data = {
                        "course_code": course_code,
                        "date": date_val.strftime("%d/%m/%Y"),
                        "day": date_val.strftime("%a"),
                        "time": time_val.strftime("%I:%M %p").lstrip('0'), # e.g. 4:00 PM
                        "session_type": session_type
                    }
                    st.rerun()
                    
            except Exception as e:
                st.error(f"An error occurred during analysis: {e}")

# 2. Verification UI
if "attendance_records" in st.session_state:
    st.divider()
    st.subheader("🔍 Verification")
    st.info("Review extracted attendance below. Click 'Verified & Update' to save to Google Sheets.")
    
    # Display results
    st.json(st.session_state.attendance_records)
    
    col_v1, col_v2 = st.columns(2)
    
    if col_v1.button("✅ Verified & Update Sheets", type="primary"):
        with st.spinner("Updating Google Sheet..."):
            try:
                fd = st.session_state.form_data
                result = update_attendance(
                    fd["course_code"], 
                    fd["date"], 
                    fd["time"], 
                    fd["day"], 
                    fd["session_type"], 
                    st.session_state.attendance_records
                )
                if result:
                    st.success("🎉 Google Sheet updated successfully!")
                    # Clear session state
                    del st.session_state.attendance_records
                    del st.session_state.form_data
                else:
                    st.error("Failed to update Google Sheet. Please check the course code.")
            except Exception as e:
                st.error(f"Update error: {e}")
                
    if col_v2.button("❌ Cancel"):
        if "attendance_records" in st.session_state:
            del st.session_state.attendance_records
        if "form_data" in st.session_state:
            del st.session_state.form_data
        st.rerun()
