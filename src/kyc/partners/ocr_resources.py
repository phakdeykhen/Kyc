"""Superadmin OCR resource library (`/api/admin/console/ocr-resources`).

A superadmin uploads a photo (an ID card, a passport page, a printed Khmer page). The platform keeps
the original, encrypted in the capture store, finds its text lines and reads each one; the admin
corrects the text (the label), removes wrong boxes or draws missing ones. Labelled lines export as
line images plus labels.csv, the format used to check and fine-tune the Khmer OCR models.

Resources are never linked to a verification session. Photos are re-encoded on upload, so camera
metadata (location, device) is not kept. Each change is written to the platform audit log.
"""

import csv
from datetime import datetime, timezone
import hashlib
from io import BytesIO, StringIO
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL
import zipfile

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field
import sqlalchemy as sa

from kyc.db.partner_models import OcrResource
from kyc.documents.text_lines import TextLine, find_lines
from kyc.engines.capture_quality import CaptureRejected, decode_capture
from kyc.partners import admin_console as console
from kyc.partners import service
from kyc.partners.auth import Superadmin

router = APIRouter(prefix="/api/admin/console/ocr-resources", tags=["partner administration"])
ADMIN = "PLATFORM_ADMIN"
# Capture-store scope of resource photos: no organization or session owns them.
OCR_RESOURCE_NAMESPACE = uuid5(NAMESPACE_URL, "kyc:ocr-resources")
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_LINES = 300
Kind = Literal["ID_CARD", "PASSPORT", "DOCUMENT", "OTHER"]


class LineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    box: tuple[int, int, int, int]
    text: str = Field(default="", max_length=500)
    score: float | None = Field(default=None, ge=0, le=1)
    label: str | None = Field(default=None, max_length=500)


class ResourceChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    kind: Kind | None = None
    lines: list[LineIn] | None = Field(default=None, max_length=MAX_LINES)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _store(request: Request):
    store = request.app.state.capture_store
    if store is None:
        raise HTTPException(503, detail="Encrypted photo storage is not configured on this server.")
    return store


def _row(db, resource_id: UUID) -> OcrResource:
    row = db.get(OcrResource, resource_id)
    if row is None:
        raise HTTPException(404, detail="Resource not found.")
    return row


def _image(request: Request, row: OcrResource) -> Image.Image:
    data = _store(request).get(row.object_ref, OCR_RESOURCE_NAMESPACE, row.id, row.id)
    return Image.open(BytesIO(data)).convert("RGB")


def _reader(request: Request):
    processor = getattr(request.app.state, "document_processor", None)
    ocr = getattr(processor, "ocr", None)
    return ocr, getattr(ocr, "line_model", None), getattr(processor, "languages", ("khm", "eng"))


def read_lines(image: Image.Image, ocr, model, languages) -> tuple[list[dict], str]:
    """Find the lines and read each crop: the neural Khmer line model when loaded, else Tesseract."""
    lines = find_lines(image, ocr, languages)
    crops = [image.crop(line.padded(image.size)) for line in lines]
    if model is not None:
        texts, engine = model.recognize(crops), f"khmer-line {getattr(model, 'version', '')}".strip()
    elif ocr is not None:
        texts = []
        for crop in crops:
            text, confidence = ocr.reread(crop, (0.0, 0.0, 1.0, 1.0), languages, "", mode=7)
            texts.append((text, confidence))
        engine = "tesseract"
    else:
        texts, engine = [("", 0.0)] * len(crops), "none"
    rows = [{"box": list(line.box), "text": text, "score": round(float(score), 3), "label": None}
            for line, (text, score) in zip(lines, texts)]
    # Boxes the reader could make nothing of are patterns or stains, not text.
    rows = [row for row in rows if len(row["text"].replace(" ", "")) >= 2 and row["score"] >= 0.35]
    return rows, f"lines: tesseract psm11 + ink detector; text: {engine}"


def _summary(row: OcrResource, people) -> dict:
    labelled = sum(1 for line in row.lines if line.get("label"))
    return {"id": row.id, "title": row.title, "kind": row.kind, "width": row.width, "height": row.height,
            "lines": len(row.lines), "labelled": labelled, "engine": row.engine,
            "created_at": service.aware(row.created_at), "updated_at": service.aware(row.updated_at),
            "created_by": console._who(row.created_by, people)}


@router.get("")
def list_resources(admin: Superadmin, kind: Kind | None = None, q: Annotated[str | None, Field(max_length=80)] = None):
    query = sa.select(OcrResource).order_by(OcrResource.created_at.desc()).limit(500)
    if kind:
        query = query.where(OcrResource.kind == kind)
    if q:
        query = query.where(OcrResource.title.ilike(f"%{q.strip()}%"))
    rows = list(admin.db.scalars(query))
    people = console._people(admin.db)
    items = [_summary(row, people) for row in rows]
    total_lines = sum(item["lines"] for item in items)
    labelled = sum(item["labelled"] for item in items)
    return {"items": items, "total": len(items), "summary": [
        console._tile("Photos", len(items)), console._tile("Text lines found", total_lines),
        console._tile("Lines with checked text", labelled)]}


@router.post("", status_code=201)
async def upload_resource(admin: Superadmin, file: Annotated[UploadFile, File()],
                          title: Annotated[str, Form(min_length=1, max_length=160)],
                          kind: Annotated[Kind, Form()] = "DOCUMENT"):
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, detail="The photo is larger than 15 MB.")
    settings = admin.request.app.state.settings
    try:
        capture = decode_capture(data, max_bytes=MAX_UPLOAD_BYTES, max_pixels=settings.max_capture_pixels)
    except CaptureRejected as rejected:
        raise HTTPException(422, detail=str(rejected)) from None
    image = Image.fromarray(capture.pixels)  # EXIF orientation applied; metadata dropped
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=95)
    stored_bytes = buffer.getvalue()
    ocr, model, languages = _reader(admin.request)
    store = _store(admin.request)
    # OCR takes seconds: off the event loop, so other requests keep being served.
    lines, engine = await run_in_threadpool(read_lines, image, ocr, model, languages)
    resource_id = uuid4()
    stored = await run_in_threadpool(store.put, OCR_RESOURCE_NAMESPACE, resource_id, resource_id, stored_bytes)
    row = OcrResource(id=resource_id, title=title.strip(), kind=kind, created_by=admin.actor.actor_id, object_ref=stored.ref,
                      sha256=hashlib.sha256(stored_bytes).hexdigest(), width=image.width, height=image.height,
                      lines=lines, engine=engine[:160])
    admin.db.add(row)
    admin.db.flush()
    service.audit(admin.db, None, ADMIN, admin.actor.actor_id, "OCR_RESOURCE_ADDED", request=admin.request,
                  target_type="ocr_resource", target_id=row.id, kind=kind, lines=len(lines))
    return _detail(row, admin)


def _detail(row: OcrResource, admin) -> dict:
    return _summary(row, console._people(admin.db)) | {"line_items": [
        {"index": index, **line} for index, line in enumerate(row.lines)]}


@router.get("/export")
def export_labels(admin: Superadmin, kind: Kind | None = None):
    """Checked lines as a zip: one PNG per line and labels.csv (file,label,read_as)."""
    query = sa.select(OcrResource).order_by(OcrResource.created_at)
    if kind:
        query = query.where(OcrResource.kind == kind)
    archive, table = BytesIO(), StringIO()
    writer = csv.writer(table)
    writer.writerow(["file", "label", "read_as"])
    count = 0
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for row in admin.db.scalars(query):
            checked = [(index, line) for index, line in enumerate(row.lines) if line.get("label")]
            if not checked:
                continue
            image = _image(admin.request, row)
            for index, line in checked:
                crop = image.crop(TextLine(tuple(line["box"])).padded(image.size))
                name = f"lines/{row.id}_{index:03d}.png"
                png = BytesIO()
                crop.save(png, "PNG")
                bundle.writestr(name, png.getvalue())
                writer.writerow([name, line["label"], line.get("text", "")])
                count += 1
        bundle.writestr("labels.csv", table.getvalue())
    service.audit(admin.db, None, ADMIN, admin.actor.actor_id, "OCR_RESOURCES_EXPORTED", request=admin.request,
                  target_type="ocr_resource", lines=count)
    return Response(archive.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="ocr-lines.zip"', "Cache-Control": "no-store"})


@router.get("/{resource_id}")
def get_resource(resource_id: UUID, admin: Superadmin):
    return _detail(_row(admin.db, resource_id), admin)


@router.get("/{resource_id}/image")
def resource_image(resource_id: UUID, admin: Superadmin):
    row = _row(admin.db, resource_id)
    data = _store(admin.request).get(row.object_ref, OCR_RESOURCE_NAMESPACE, row.id, row.id)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.get("/{resource_id}/lines/{index}/image")
def line_image(resource_id: UUID, index: int, admin: Superadmin):
    row = _row(admin.db, resource_id)
    if not 0 <= index < len(row.lines):
        raise HTTPException(404, detail="Line not found.")
    image = _image(admin.request, row)
    crop = image.crop(TextLine(tuple(row.lines[index]["box"])).padded(image.size))
    png = BytesIO()
    crop.save(png, "PNG")
    return Response(png.getvalue(), media_type="image/png", headers={"Cache-Control": "private, no-store"})


@router.patch("/{resource_id}")
def change_resource(resource_id: UUID, body: ResourceChange, admin: Superadmin):
    row = _row(admin.db, resource_id)
    if body.title is not None:
        row.title = body.title
    if body.kind is not None:
        row.kind = body.kind
    if body.lines is not None:
        lines = []
        for line in body.lines:
            x0, y0, x1, y1 = line.box
            x0, x1 = sorted((max(0, min(row.width, x0)), max(0, min(row.width, x1))))
            y0, y1 = sorted((max(0, min(row.height, y0)), max(0, min(row.height, y1))))
            if x1 - x0 < 4 or y1 - y0 < 4:
                raise HTTPException(422, detail="Each line box must be at least 4 pixels wide and high.")
            label = (line.label or "").strip() or None
            lines.append({"box": [x0, y0, x1, y1], "text": line.text, "score": line.score, "label": label})
        row.lines = lines
    row.updated_at = _now()
    service.audit(admin.db, None, ADMIN, admin.actor.actor_id, "OCR_RESOURCE_CHANGED", request=admin.request,
                  target_type="ocr_resource", target_id=row.id, lines=len(row.lines))
    return _detail(row, admin)


@router.post("/{resource_id}/read-again")
def read_again(resource_id: UUID, admin: Superadmin, index: int | None = None):
    """Find the lines again (all checked text is kept only for boxes that stay), or re-read one box."""
    row = _row(admin.db, resource_id)
    image = _image(admin.request, row)
    ocr, model, languages = _reader(admin.request)
    if index is not None:
        if not 0 <= index < len(row.lines):
            raise HTTPException(404, detail="Line not found.")
        crop = image.crop(TextLine(tuple(row.lines[index]["box"])).padded(image.size))
        if model is not None:
            text, score = model.recognize([crop])[0]
        elif ocr is not None:
            text, score = ocr.reread(crop, (0.0, 0.0, 1.0, 1.0), languages, "", mode=7)
        else:
            raise HTTPException(503, detail="No OCR engine is available.")
        lines = [dict(line) for line in row.lines]
        lines[index] |= {"text": text, "score": round(float(score), 3)}
        row.lines = lines
    else:
        labels = {tuple(line["box"]): line.get("label") for line in row.lines if line.get("label")}
        lines, engine = read_lines(image, ocr, model, languages)
        for line in lines:
            line["label"] = labels.get(tuple(line["box"]))
        row.lines, row.engine = lines, engine[:160]
    row.updated_at = _now()
    return _detail(row, admin)


@router.delete("/{resource_id}")
def delete_resource(resource_id: UUID, admin: Superadmin):
    row = _row(admin.db, resource_id)
    store = admin.request.app.state.capture_store
    if store is not None:
        store.delete(row.object_ref)
    admin.db.delete(row)
    service.audit(admin.db, None, ADMIN, admin.actor.actor_id, "OCR_RESOURCE_DELETED", request=admin.request,
                  target_type="ocr_resource", target_id=resource_id)
    return {"id": resource_id, "deleted": True}
