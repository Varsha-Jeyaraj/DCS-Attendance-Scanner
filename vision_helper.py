"""Reads a signed attendance sheet (a photo or a PDF scan) with Google Gemini."""
from __future__ import annotations

import io
import json
import logging

from google import genai
from google.genai import types
from PIL import Image, ImageOps, UnidentifiedImageError

from config import get_secret

log = logging.getLogger(__name__)

DEFAULT_MODEL = "gemini-3.5-flash"  # override with the GEMINI_MODEL secret when Google retires a model
MAX_SIDE = 2400  # pixels; larger photos are scaled down before sending
MAX_PDF_BYTES = 18 * 1024 * 1024  # Gemini accepts up to 20 MB per request when files are sent inline
MAX_FILES = 10

PROMPT = """
You are processing photos or scanned PDFs of a university attendance sheet.
The sheet may be split across several images or PDF pages; read every one of them.
A page may be rotated (sideways or upside down), tilted or photographed at an angle; read it in its correct orientation.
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


def _content_for(data: bytes, label: str = "That file"):
    """What to send to Gemini for an uploaded file: a scaled-down image, or the PDF as-is."""
    if is_pdf(data):
        return types.Part.from_bytes(data=data, mime_type="application/pdf")
    try:
        image = Image.open(io.BytesIO(data))
        # Phones often store a portrait photo as landscape pixels plus an EXIF "rotate" tag.
        # Apply that tag now, since it is lost when the image is re-encoded for Gemini.
        image = ImageOps.exif_transpose(image)
        image = image.convert("RGB")
    except (UnidentifiedImageError, OSError) as e:
        raise UnreadableFile(f"{label} is not an image or PDF we can read. Upload a JPG, PNG, WebP or PDF.") from e
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    return image


def _normalize_status(value) -> str:
    return "P" if str(value).strip().upper().startswith("P") else "Ab"


def analyze_attendance_sheet(files: list[tuple[str, bytes]]) -> dict[str, str]:
    """Return {registration number: "P" or "Ab"} for every row Gemini can read.

    files is a list of (file name, bytes) for the uploaded pages: JPG, PNG or WebP photos
    and/or PDFs (all pages are read). They are sent together in one request so a sheet
    split over several pages is read as one.
    Raises UnreadableFile if any file is neither an image nor a PDF, or if the PDFs are too large.
    """
    if not files:
        raise UnreadableFile("Upload at least one photo or PDF of the attendance sheet.")
    if len(files) > MAX_FILES:
        raise UnreadableFile(f"Upload at most {MAX_FILES} files at a time.")
    pdf_bytes = sum(len(data) for _, data in files if is_pdf(data))
    if pdf_bytes > MAX_PDF_BYTES:
        raise UnreadableFile("The PDFs are too large together (over 18 MB). Scan at a lower resolution or upload fewer pages.")

    api_key = get_secret("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not set.")

    contents = [_content_for(data, f'"{name}"') for name, data in files]

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=str(get_secret("GEMINI_MODEL") or DEFAULT_MODEL),
        contents=[*contents, PROMPT],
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
