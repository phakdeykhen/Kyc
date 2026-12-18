"""Superadmin OCR resource library: upload, line boxes, checked text, export and delete; superadmins only."""

from io import BytesIO
import zipfile

from PIL import Image, ImageDraw, ImageFont

from tests.helpers import multipart
from tests.partner_helpers import PortalCase
from tests.test_capture_store import keyring

BASE = "/api/admin/console/ocr-resources"


def page() -> bytes:
    """A synthetic printed page: three lines of large text on white."""
    image = Image.new("RGB", (1200, 700), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=64)
    except TypeError:  # Pillow without scalable default font
        font = ImageFont.load_default()
    for row, text in enumerate(("KINGDOM OF CAMBODIA", "NATION RELIGION KING", "IDKHM2503704825<<<<<")):
        draw.text((120, 120 + row * 170), text, fill="black", font=font)
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=95)
    return buffer.getvalue()


class OcrResourceTests(PortalCase):
    extra_settings = {"capture_encryption_keys": keyring("ocr-resource-test")}

    async def upload(self, browser, title="Synthetic page", kind="DOCUMENT"):
        body, content_type = multipart({"title": title, "kind": kind}, [("file", "page.jpg", "image/jpeg", page())])
        return await browser.request(BASE, "POST", raw=body, content_type=content_type)

    async def test_upload_find_lines_check_text_export_and_delete(self):
        admin = await self.admin()
        code, resource, _ = await self.upload(admin)
        self.assertEqual(code, 201, resource)
        self.assertEqual((resource["width"], resource["height"], resource["kind"]), (1200, 700, "DOCUMENT"))
        self.assertGreaterEqual(len(resource["line_items"]), 3, resource["line_items"])
        tops = [line["box"][1] for line in resource["line_items"]]
        self.assertEqual(tops, sorted(tops))  # top to bottom
        rid = resource["id"]

        code, image, headers = await admin.get(f"{BASE}/{rid}/image")
        self.assertEqual((code, headers["content-type"]), (200, "image/jpeg"))
        code, crop, headers = await admin.get(f"{BASE}/{rid}/lines/0/image")
        self.assertEqual((code, headers["content-type"]), (200, "image/png"))

        # The admin confirms the first line's text, removes the others and draws one box by hand.
        first = resource["line_items"][0]
        lines = [{"box": first["box"], "text": first["text"], "score": first["score"], "label": "KINGDOM OF CAMBODIA"},
                 {"box": [100, 450, 1100, 560], "text": "", "label": None}]
        code, changed, _ = await admin.patch(f"{BASE}/{rid}", {"lines": lines, "title": "Checked page"})
        self.assertEqual(code, 200, changed)
        self.assertEqual((changed["title"], changed["lines"], changed["labelled"]), ("Checked page", 2, 1))
        code, bad, _ = await admin.patch(f"{BASE}/{rid}", {"lines": [{"box": [5, 5, 6, 6]}]})
        self.assertEqual(code, 422, bad)

        code, reread, _ = await admin.post(f"{BASE}/{rid}/read-again?index=1")
        self.assertEqual(code, 200, reread)

        code, listed, _ = await admin.get(BASE)
        self.assertEqual([item["id"] for item in listed["items"]], [rid])

        code, archive, headers = await admin.request(f"{BASE}/export", "GET")
        self.assertEqual((code, headers["content-type"]), (200, "application/zip"))
        with zipfile.ZipFile(BytesIO(archive if isinstance(archive, bytes) else archive.encode("latin-1"))) as bundle:
            labels = bundle.read("labels.csv").decode()
            self.assertIn("KINGDOM OF CAMBODIA", labels)
            self.assertEqual(len([name for name in bundle.namelist() if name.endswith(".png")]), 1)

        code, _, _ = await admin.delete(f"{BASE}/{rid}")
        self.assertEqual(code, 200)
        self.assertEqual((await admin.get(f"{BASE}/{rid}"))[0], 404)

    async def test_partners_cannot_reach_the_library(self):
        browser, _ = await self.approved_partner()
        code, _, _ = await browser.get(BASE)
        self.assertIn(code, (401, 403))
        code, _, _ = await self.upload(browser)
        self.assertIn(code, (401, 403))
