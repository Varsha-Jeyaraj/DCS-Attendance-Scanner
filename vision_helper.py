import os
import json
from google import genai
from google.genai import types

def analyze_attendance_sheet(image) -> dict:
    """
    Sends the image to Gemini 1.5 Pro / Flash to extract attendance from rows.
    Returns a dictionary mapping student identifiers (like Roll Number or Name) to their status ("P" or "Ab").
    """
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY environment variable not set.")
        
    client = genai.Client(api_key=api_key)
    
    prompt = """
    You are an AI assistant designed to process attendance sheets.
    Look at the uploaded image of an attendance sheet.
    Extract the "Reg. No." (Registration Number) and their attendance status from EVERY row.
    The Reg. No. format is typically like "2024/CSC/001".
    If a row has a signature or indicates present, mark the status as "P".
    If a row has "AB" or indicates absent, mark the status as "Ab".
    Return ONLY a valid JSON dictionary where keys are precise "Reg. No." strings and values are their status ("P" or "Ab"), for example: {"2024/CSC/001": "P", "2024/CSC/002": "Ab"}
    """
    
    # We use gemini-2.5-flash as it's fast and multimodal.
    response = client.models.generate_content(
        model='gemini-2.5-flash',
        contents=[
            image,
            prompt
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
        )
    )
    
    try:
        data = json.loads(response.text)
        if isinstance(data, dict):
            return data
        else:
            print("Warning: Gemini did not return a dictionary.")
            return {}
    except json.JSONDecodeError:
        print(f"Failed to parse JSON from response: {response.text}")
        return {}
