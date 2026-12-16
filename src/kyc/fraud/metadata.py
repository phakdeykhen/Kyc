"""Reads fraud-relevant markers from an uploaded file's own metadata.

Only three facts leave this module: a recognized editor name, a screenshot marker and
the capture date. GPS, device serials and every other tag are ignored and never stored.
"""

from datetime import date, datetime
from io import BytesIO
import re

from PIL import Image, UnidentifiedImageError

EDITORS = ("photoshop", "gimp", "lightroom", "pixelmator", "affinity photo", "paint.net", "picsart", "snapseed",
           "canva", "fotor", "photopea", "facetune", "remini", "meitu", "photoroom")
SCREENSHOT = re.compile(rb"screenshot", re.IGNORECASE)
# Only XMP fields that name the software that made or changed the file. Namespace prefixes such as
# `photoshop:DateCreated`, which iPhone and other camera photos carry unedited, are never matched.
XMP_TOOLS = re.compile(rb"(?:CreatorTool|softwareAgent|Software)(?:\s*=\s*\"([^\"]*)\"|>([^<]*)<)", re.IGNORECASE)


def xmp_tools(xmp: bytes) -> bytes:
    return b" ".join(attribute or element for attribute, element in XMP_TOOLS.findall(xmp)).lower()


def read(data: bytes) -> tuple[str | None, bool, date | None]:
    try:
        with Image.open(BytesIO(data)) as image:
            exif = image.getexif()
            texts = [str(exif.get(tag, "")) for tag in (0x0131, 0x010E)]          # Software, ImageDescription
            details = exif.get_ifd(0x8769)                                       # Exif IFD
            comment = details.get(0x9286, b"")                                   # UserComment
            texts.append(comment.decode("latin-1", "ignore") if isinstance(comment, bytes) else str(comment))
            texts.extend(str(image.info.get(key, "")) for key in ("Software", "Description", "Comment"))
            xmp = image.info.get("XML:com.adobe.xmp") or image.info.get("xmp") or b""
            xmp = xmp.encode() if isinstance(xmp, str) else xmp
            original = details.get(0x9003)                                       # DateTimeOriginal
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        return None, False, None
    joined = " ".join(texts).lower()
    tools = xmp_tools(xmp)
    editor = next((name for name in EDITORS if name in joined or name.encode() in tools), None)
    screenshot = "screenshot" in joined or bool(SCREENSHOT.search(xmp))
    captured = None
    if original:
        try:
            captured = datetime.strptime(str(original).strip()[:19], "%Y:%m:%d %H:%M:%S").date()
        except ValueError:
            captured = None
    return editor, screenshot, captured
