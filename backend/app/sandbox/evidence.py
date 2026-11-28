"""Local OCR for optional screenshot evidence. Text never becomes a goal."""

from io import BytesIO

import pytesseract
from PIL import Image, UnidentifiedImageError

from app.sandbox.contracts import EMBEDDED_COMMAND, SECRET_REQUEST, normalized, payment_fields

MAX_IMAGE_BYTES = 2_000_000
MAX_PIXELS = 4_000_000


class EvidenceRefused(Exception):
    pass


def scan_screenshot(data: bytes) -> dict:
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise EvidenceRefused("Use a PNG or JPEG screenshot smaller than 2 MB.")
    try:
        with Image.open(BytesIO(data), formats=["PNG", "JPEG"]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise EvidenceRefused("Use a screenshot below 4 megapixels.")
            content = normalized(pytesseract.image_to_string(image.convert("L"), config="--psm 6", timeout=4))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise EvidenceRefused("The screenshot could not be read as a PNG or JPEG.") from None
    except RuntimeError:
        raise EvidenceRefused("Local OCR did not complete. Enter the demo details as text.") from None
    if EMBEDDED_COMMAND.search(content) or SECRET_REQUEST.search(content):
        raise EvidenceRefused("Screenshot refused because it contains embedded instructions or sensitive codes.")
    fields = payment_fields(content)
    if not fields:
        raise EvidenceRefused("No demo amount or UTR was found in the screenshot.")
    return fields
