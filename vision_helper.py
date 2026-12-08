"""Reads a signed attendance sheet (a photo or a PDF scan) with Google Gemini."""
from __future__ import annotations

import io
import json
import logging

from google import genai
from google.genai import types
from PIL import Image, UnidentifiedImageError

from config import get_secret

log = logging.getLogger(__name__)

MODEL = "gemini-2.5-flash"
MAX_SIDE = 2400  # pixels; larger photos are scaled down before sending
MAX_PDF_BYTES = 18 * 1024 * 1024  # Gemini accepts up to 20 MB per request when the file is sent inline

PROMPT = """
You are processing a photo or scanned PDF of a university attendance sheet.
It may have several pages; read every page.
Extract the "Reg. No." (registration number) and attendance status from EVERY student row.
Registration numbers look like "2024/CSC/001".
If a row has a signature or otherwise shows the student was present, the status is "P".
If a row is marked "AB", is crossed out, or shows the student was absent, the status is "Ab".
Return ONLY a JSON object whose keys are the exact registration numbers and whose values are "P" or "Ab",
for example: {"2024/CSC/001": "P", "2024/CSC/002": "Ab"}
"""


class UnreadableFile(ValueError):
    """The upload is not an image or PDF that can be read."""


def is_pdf(data: bytes) -> bool:
    return data[:1024].lstrip().startswith(b"%PDF")


def _content_for(data: bytes):
    """What to send to Gemini for an uploaded file: a scaled-down image, or the PDF as-is."""
    if is_pdf(data):
        if len(data) > MAX_PDF_BYTES:
            raise UnreadableFile("That PDF is too large (over 18 MB). Scan at a lower resolution or upload fewer pages.")
        return types.Part.from_bytes(data=data, mime_type="application/pdf")
    try:
        image = Image.open(io.BytesIO(data))
        image = image.convert("RGB")
    except (UnidentifiedImageError, OSError) as e:
        raise UnreadableFile("That file is not an image or PDF we can read. Upload a JPG, PNG, WebP or PDF.") from e
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    return image


def _normalize_status(value) -> str:
    return "P" if str(value).strip().upper().startswith("P") else "Ab"


def analyze_attendance_sheet(data: bytes) -> dict[str, str]:
    """Return {registration number: "P" or "Ab"} for every row Gemini can read.

    data is the uploaded file: a JPG, PNG or WebP photo, or a PDF (all pages are read).
    Raises UnreadableFile if it is neither.
    """
    api_key = get_secret("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not set.")

    content = _content_for(data)

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=MODEL,
        contents=[content, PROMPT],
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
