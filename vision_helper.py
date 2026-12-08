"""Reads a photo of a signed attendance sheet with Google Gemini."""
from __future__ import annotations

import json
import logging

from google import genai
from google.genai import types

from config import get_secret

log = logging.getLogger(__name__)

MODEL = "gemini-2.5-flash"
MAX_SIDE = 2400  # pixels; larger photos are scaled down before sending

PROMPT = """
You are processing a photo of a university attendance sheet.
Extract the "Reg. No." (registration number) and attendance status from EVERY student row.
Registration numbers look like "2024/CSC/001".
If a row has a signature or otherwise shows the student was present, the status is "P".
If a row is marked "AB", is crossed out, or shows the student was absent, the status is "Ab".
Return ONLY a JSON object whose keys are the exact registration numbers and whose values are "P" or "Ab",
for example: {"2024/CSC/001": "P", "2024/CSC/002": "Ab"}
"""


def _normalize_status(value) -> str:
    return "P" if str(value).strip().upper().startswith("P") else "Ab"


def analyze_attendance_sheet(image) -> dict[str, str]:
    """Return {registration number: "P" or "Ab"} for every row Gemini can read."""
    api_key = get_secret("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not set.")

    image = image.convert("RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE))

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=MODEL,
        contents=[image, PROMPT],
        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0),
    )

    try:
        data = json.loads(response.text)
    except (json.JSONDecodeError, TypeError):
        log.warning("Gemini returned text that is not JSON: %.500s", response.text)
        return {}
    if not isinstance(data, dict):
        log.warning("Gemini returned %s instead of an object", type(data).__name__)
        return {}

    return {str(reg).strip(): _normalize_status(status) for reg, status in data.items() if str(reg).strip()}
