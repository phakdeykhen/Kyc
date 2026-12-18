"""Document engine orchestration (Phase 3): classify, extract, validate, persist.

Runs after every required side has passed the capture gate (DOCUMENT_PROCESSING).
Outcomes:
  ACCEPTED   fields stored encrypted, checks recorded, DOCUMENT_ACCEPTED fired
  RECAPTURE  wrong/unrecognized document or unreadable critical fields; captures
             cleared, RECAPTURE_REQUIRED fired (back to DOCUMENT_REQUIRED)
  NO_ADAPTER / UNAVAILABLE / ERROR  session stays in DOCUMENT_PROCESSING for retry
Raw OCR text and field values are PII: they never enter checks or audit logs.
"""

import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
import logging
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session, sessionmaker

from kyc.api.dependencies import TenantContext
from kyc.core.crypto import FieldCipher
from kyc.db.models import AuditLog, BarcodeResult, DocumentCheck, DocumentField, DocumentImage, IdentityDocument, KYCSession, MRZResult
from kyc.db.session import set_tenant
from kyc.documents.adapters import adapter_for
from kyc.documents.preprocess import normalize, prepare_side
from kyc.documents.field_ocr import read_khmer_fields
from kyc.documents.refine import installed_languages, refine_numeric_words
from kyc.documents.requirements import requirement_for
from kyc.domain.enums import CheckResult, SessionStatus
from kyc.domain.identity import OCRLine
from kyc.domain.state_machine import Event
from kyc.engines.capture_quality import HeuristicDocumentQualityEngine, decode_capture
from kyc.engines.contracts import CheckEvidence
from kyc.mrz.reader import read_mrz_lines
from kyc.barcode import engine as barcode_engine
from kyc.barcode.evaluate import assess as assess_barcodes
from kyc.barcode.signatures import TrustStore
from kyc.mrz import parser as mrz_parser
from kyc.documents.iso3166 import ICAO_NON_STATE, to_alpha2
from kyc.services.sessions import apply_event, is_expired
from kyc.storage.captures import CaptureStore

log = logging.getLogger(__name__)
SYSTEM_ACTOR = "document-engine"


@dataclass(frozen=True)
class ProcessingOutcome:
    status: str
    reason_codes: tuple[str, ...] = ()


class DocumentProcessor:
    def __init__(self, factory: sessionmaker, store: CaptureStore | None, cipher: FieldCipher | None, ocr,
                 languages: tuple[str, ...], max_pixels: int):
        self.factory = factory
        self.store = store
        self.cipher = cipher
        self.ocr = ocr
        self.languages = languages
        self.max_pixels = max_pixels
        self.quality = HeuristicDocumentQualityEngine()
        self.trust_store = TrustStore()

    def unavailable_reason(self) -> str | None:
        if self.store is None:
            return "CAPTURE_STORAGE_NOT_CONFIGURED"
        if self.cipher is None:
            return "PII_ENCRYPTION_NOT_CONFIGURED"
        if self.ocr is None or not self.ocr.is_available(self.languages):
            return "OCR_ENGINE_UNAVAILABLE"
        return None

    # Entry point ------------------------------------------------------------------
    def process(self, organization_id: UUID, session_id: UUID, request_id: UUID, today: date | None = None,
                wait: bool = True) -> ProcessingOutcome:
        """wait=False (document workers, Phase 18): return BUSY at once when another worker holds the session."""
        tenant = TenantContext(organization_id, actor_id=SYSTEM_ACTOR)
        try:
            with self.factory() as db, db.begin():
                set_tenant(db, organization_id)
                return self._process(db, tenant, session_id, request_id, today or date.today(), wait)
        except Exception as error:  # noqa: BLE001 - recorded, session left for retry
            log.warning("Document processing failed for a session: %s", type(error).__name__)
            with self.factory() as db, db.begin():
                set_tenant(db, organization_id)
                db.add(AuditLog(organization_id=organization_id, session_id=session_id, actor_id=SYSTEM_ACTOR,
                                action="DOCUMENT_PROCESSING_FAILED", request_id=request_id,
                                reason_codes=[type(error).__name__], event_metadata={}))
            return ProcessingOutcome("ERROR", (type(error).__name__,))

    def _audit_once(self, db: Session, record: KYCSession, tenant: TenantContext, request_id: UUID, action: str) -> None:
        exists = db.scalar(sa.select(AuditLog.id).where(AuditLog.organization_id == record.organization_id,
                                                        AuditLog.session_id == record.id, AuditLog.action == action,
                                                        AuditLog.to_status == record.status.value).limit(1))
        if not exists:
            db.add(AuditLog(organization_id=tenant.organization_id, session_id=record.id, actor_id=tenant.actor_id,
                            action=action, request_id=request_id, from_status=record.status.value,
                            to_status=record.status.value, reason_codes=[action], event_metadata={"version": record.version}))

    def _process(self, db: Session, tenant: TenantContext, session_id: UUID, request_id: UUID, today: date,
                 wait: bool = True) -> ProcessingOutcome:
        query = sa.select(KYCSession).where(KYCSession.id == session_id, KYCSession.organization_id == tenant.organization_id)
        record = db.scalar(query.with_for_update(skip_locked=not wait))
        if record is None:
            # Without waiting, a locked row reads as absent: tell the two cases apart.
            return ProcessingOutcome("BUSY" if not wait and db.scalar(sa.select(query.exists())) else "NOT_FOUND")
        if is_expired(record):
            apply_event(db, record, tenant, Event.EXPIRE, request_id)
            return ProcessingOutcome("EXPIRED")
        if record.status != SessionStatus.DOCUMENT_PROCESSING:
            return ProcessingOutcome("NOT_READY")
        adapter = adapter_for(record.expected_document_type)
        if adapter is None:
            self._audit_once(db, record, tenant, request_id, "DOCUMENT_ADAPTER_UNAVAILABLE")
            return ProcessingOutcome("NO_ADAPTER", ("DOCUMENT_ADAPTER_UNAVAILABLE",))
        reason = self.unavailable_reason()
        if reason:
            self._audit_once(db, record, tenant, request_id, reason)
            return ProcessingOutcome("UNAVAILABLE", (reason,))

        document = db.scalar(sa.select(IdentityDocument).where(IdentityDocument.organization_id == record.organization_id,
                                                               IdentityDocument.session_id == record.id)
                             .order_by(IdentityDocument.created_at))
        images = {image.side: image for image in db.scalars(sa.select(DocumentImage).where(
            DocumentImage.organization_id == record.organization_id, DocumentImage.session_id == record.id))}
        aspect = requirement_for(record.expected_document_type).aspect_ratio
        sides = adapter.required_sides()
        if document is None or any(side not in images for side in sides):
            return self._recapture(db, record, tenant, document, images, request_id, ("CAPTURES_INCOMPLETE",))

        lines: dict[str, list[OCRLine]] = {}
        prepared_images = {}
        located: dict[str, bool] = {}
        barcodes: dict[str, list] = {}
        front_settled = False
        for index, side in enumerate(sides):
            # When the first upload is already a recognised front with a check-digit-valid MRZ, the other side
            # (a Khmer ID's flag side) gets one reading pass instead of four: it has no identity text, and those
            # passes took ~40% of the OCR time on the shared 2-vCPU server. A swapped upload still gets them all.
            light = index > 0 and front_settled
            image = images[side]
            data = self.store.get(image.encrypted_object_ref, record.organization_id, record.id, image.id)
            capture = decode_capture(data, max_bytes=len(data), max_pixels=self.max_pixels)
            barcodes[side] = barcode_engine.decode(capture.pixels)
            prepared_images[side], located[side] = prepare_side(capture.pixels, aspect, self.quality, normalize_text=False)
            prepared = normalize(prepared_images[side])
            layout = getattr(adapter, "layout", None)
            viz = layout.viz_regions.get(side) if layout else None
            if layout and layout.mrz_on_front:
                viz = layout.viz_regions.get("FRONT")
            languages = self.languages
            if layout and layout.ocr_languages and set(layout.ocr_languages) <= self.ocr.available_languages():
                languages = layout.ocr_languages  # e.g. Latin-script foreign documents need no Khmer model
            region = layout.mrz_regions.get(side) if layout else None
            if layout and getattr(layout, "mrz_on_front", False):
                # Either upload may be the MRZ side, so both get the MRZ pass (Phase 18 real-card test).
                region = layout.mrz_regions.get("FRONT")
            sparse = not light and layout and layout.khmer_field_regions and viz and hasattr(self.ocr, "read_region")
            mrz_pass = not light and region and hasattr(self.ocr, "read_region")
            # The block, sparse and MRZ passes read the same image independently. Each is a Tesseract process,
            # so they run side by side (both vCPUs on the shared server) and are combined in the original order.
            with ThreadPoolExecutor(max_workers=3) as pool:
                block = pool.submit(self.ocr.read_region, prepared, viz, languages) if viz and hasattr(self.ocr, "read_region") \
                    else pool.submit(self.ocr.read_lines, prepared, languages)
                sparse_read = pool.submit(self.ocr.read_region, prepared, viz, languages, mode=11) if sparse else None
                # Dedicated MRZ pass: ICAO alphabet only, so '<' fillers survive.
                mrz_read = pool.submit(read_mrz_lines, self.ocr, prepared, region) if mrz_pass else None
                read = block.result()
                if sparse_read is not None:
                    # Sparse text localization recovers rows that security patterns hide from block segmentation.
                    seen = {line.text for line in read}
                    read += [line for line in sparse_read.result() if line.text not in seen]
                    read.sort(key=lambda line: (line.bbox[1], line.bbox[0]))
                refinement = getattr(adapter, "numeric_refinement", None)
                installed = installed_languages(refinement.languages, self.ocr.available_languages()) if refinement else None
                if not light and refinement and installed:
                    read = refine_numeric_words(self.ocr, prepared, read, replace(refinement, languages=installed))
                if mrz_read is not None:
                    read = read + mrz_read.result()
            lines[side] = read
            if index == 0 and layout and getattr(layout, "mrz_on_front", False):
                first = adapter.classify(read, side)
                mrz_reads = [line.text for line in read if "MRZ_PASS" in line.notes]
                parsed = mrz_parser.read(mrz_reads) if mrz_reads else None
                front_settled = (first.document_side == side and first.confidence >= adapter.policy.accept_classification
                                 and parsed is not None and parsed.mrz_valid)

        capture_sides = {side: side for side in sides}
        classifications = {side: adapter.classify(lines[side], side) for side in sides}
        notes: list[str] = []
        front_class, back_class = classifications.get("FRONT"), classifications.get("BACK")
        if front_class and back_class and back_class.document_side == "FRONT" and (
                front_class.document_side != "FRONT" or back_class.confidence > front_class.confidence):
            # The sides were uploaded the wrong way round. Also covers a nearly blank back (UNKNOWN) uploaded
            # as the front, and two "front"-like images where the uploaded back is clearly the stronger front.
            # The person uploaded the sides the wrong way round; use them as they really are.
            lines["FRONT"], lines["BACK"] = lines["BACK"], lines["FRONT"]
            classifications["FRONT"], classifications["BACK"] = classifications["BACK"], classifications["FRONT"]
            capture_sides["FRONT"], capture_sides["BACK"] = "BACK", "FRONT"
            notes.append("SIDES_SWAPPED")
        primary = classifications[sides[0]]
        if primary.document_type not in (adapter.document_type,):
            code = "DOCUMENT_NOT_RECOGNIZED" if primary.confidence == 0 else "DOCUMENT_TYPE_MISMATCH"
            return self._recapture(db, record, tenant, document, images, request_id, (code,), classifications)
        if primary.confidence < adapter.policy.recapture_below or primary.document_side not in (sides[0], "DATA_PAGE"):
            return self._recapture(db, record, tenant, document, images, request_id, ("DOCUMENT_NOT_RECOGNIZED",), classifications)
        if len(sides) > 1 and classifications[sides[1]].document_side == sides[0]:
            return self._recapture(db, record, tenant, document, images, request_id, (f"{sides[1]}_SIDE_EXPECTED",), classifications)

        if layout and layout.khmer_field_regions:
            actual_side = capture_sides[sides[0]]
            lines[sides[0]] += read_khmer_fields(self.ocr, prepared_images[actual_side], adapter,
                                               lines[sides[0]], located[actual_side])
        extracted = adapter.extract_fields(lines)
        checks = adapter.validate_fields(extracted, today)
        if any(check.check_type == "REQUIRED_FIELDS" and check.result == CheckResult.FAIL for check in checks):
            return self._recapture(db, record, tenant, document, images, request_id, ("CRITICAL_FIELD_UNREADABLE",), classifications)

        layout = getattr(adapter, "layout", None)
        barcode_check, barcode_evidence = assess_barcodes(
            {capture_sides.get(side, side): reads for side, reads in barcodes.items()}, extracted, self.trust_store,
            expected=bool(layout and layout.barcode_expected))
        checks = [check for check in checks if check.check_type != "BARCODE"] + [barcode_check]
        issuer = self._issuing_country_check(extracted, record.country)
        if issuer is not None:
            checks.append(issuer)
            if issuer.details.get("issuing_country") and issuer.details.get("mrz_valid"):
                # Evidence from a check-digit-valid MRZ replaces the client's claimed country.
                document.issuing_country = issuer.details["issuing_country"]
        # The primary side identifies the card; a secondary side without cues is noted, not penalized.
        # The card is identified by its strongest correctly-placed side (e.g. a check-digit-valid back MRZ).
        confidence = max([primary.confidence] + [item.confidence for side, item in list(classifications.items())[1:]
                                                 if item.document_type == adapter.document_type and item.document_side == side])
        notes.extend(f"{side}_SIDE_UNVERIFIED" for side in sides[1:] if classifications[side].document_side == "UNKNOWN")
        classification_result = CheckResult.PASS if confidence >= adapter.policy.accept_classification else CheckResult.REVIEW
        checks.insert(0, CheckEvidence(classification_result,
                                       ("DOCUMENT_CLASSIFIED",) if classification_result == CheckResult.PASS else ("LOW_CLASSIFICATION_CONFIDENCE",),
                                       check_type="CLASSIFICATION",
                                       details={"sides": {side: {"side": item.document_side, "confidence": item.confidence}
                                                          for side, item in classifications.items()}, "notes": notes}))
        self._store_fields(db, record, document, extracted)
        document.classification_confidence = confidence
        document.side_classification = {side: {"side": item.document_side, "capture_side": capture_sides[side], "confidence": item.confidence,
                                               "document_located": located[side]} for side, item in classifications.items()}
        line_model = getattr(self.ocr, "line_model", None)
        document.extraction_version = f"{adapter.version}; {self.ocr.engine_version}" + \
            (f"; {line_model.version}" if line_model is not None else "")
        document.processed_at = datetime.now(timezone.utc)
        if extracted.document_number:
            document.document_number_hmac = self.cipher.lookup_hash(extracted.document_number, adapter.document_type.value)
        db.execute(sa.delete(MRZResult).where(MRZResult.organization_id == record.organization_id,
                                              MRZResult.session_id == record.id, MRZResult.document_id == document.id))
        mrz_check = next((check for check in checks if check.check_type == "MRZ" and "format" in check.details), None)
        if mrz_check is not None:
            consistency = next((check.details.get("field_consistency", {}) for check in checks
                                if check.check_type == "MRZ_CONSISTENCY"), {})
            db.add(MRZResult(organization_id=record.organization_id, session_id=record.id, document_id=document.id,
                             format=mrz_check.details["format"], mrz_valid=mrz_check.details["mrz_valid"],
                             check_digit_results=mrz_check.details["check_digit_results"],
                             field_consistency=consistency))
        db.execute(sa.delete(BarcodeResult).where(BarcodeResult.organization_id == record.organization_id,
                                                  BarcodeResult.session_id == record.id, BarcodeResult.document_id == document.id))
        for item in barcode_evidence:
            context = f"barcode/{record.organization_id}/{record.id}/{document.id}/{item.side}/{item.read.symbology}"
            sealed, key_version = self.cipher.seal(base64.b64encode(item.read.payload).decode(), context)
            db.add(BarcodeResult(organization_id=record.organization_id, session_id=record.id, document_id=document.id,
                                 symbology=item.read.symbology, decoded=True, format_valid=item.parsed.format_valid,
                                 signature_present=item.parsed.signature_present,
                                 signature_valid=item.signature_valid if item.parsed.signature_present else None,
                                 data_consistency={"format": item.parsed.format, "side": item.side,
                                                   "signature_reason": item.signature_reason, "fields": item.consistency},
                                 payload_ciphertext=sealed, key_version=key_version))
        for check in checks:
            db.add(DocumentCheck(organization_id=record.organization_id, session_id=record.id, document_id=document.id,
                                 check_type=check.check_type, result=check.result,
                                 evidence_metadata={"reason_codes": list(check.reason_codes), **check.details,
                                                    "adapter_version": adapter.version}))
        apply_event(db, record, tenant, Event.DOCUMENT_ACCEPTED, request_id)
        worst = sorted({check.result.value for check in checks})
        db.add(AuditLog(organization_id=tenant.organization_id, session_id=record.id, actor_id=tenant.actor_id,
                        action="DOCUMENT_EXTRACTED", request_id=request_id, from_status=SessionStatus.DOCUMENT_PROCESSING.value,
                        to_status=record.status.value, reason_codes=[code for check in checks for code in check.reason_codes
                                                                     if check.result in (CheckResult.REVIEW, CheckResult.FAIL)],
                        event_metadata={"version": record.version, "check_results": worst, "adapter_version": adapter.version}))
        db.flush()
        return ProcessingOutcome("ACCEPTED")

    @staticmethod
    def _issuing_country_check(extracted, session_country: str) -> CheckEvidence | None:
        """Compare the MRZ issuing state with the country the client declared for the session."""
        parsed = mrz_parser.read(extracted.mrz.splitlines()) if extracted.mrz else None
        if parsed is None or not parsed.issuing_state.strip("<"):
            return None
        code = parsed.issuing_state.replace("<", "")
        alpha2 = to_alpha2(code)
        details = {"issuing_state": code, "issuing_country": alpha2, "session_country": session_country,
                   "mrz_valid": parsed.mrz_valid}
        if alpha2 is None:
            result, reason = ((CheckResult.NOT_APPLICABLE, "NON_STATE_ISSUER") if code in ICAO_NON_STATE
                              else (CheckResult.REVIEW, "ISSUING_STATE_UNRECOGNIZED"))
        elif alpha2 == session_country:
            result, reason = CheckResult.PASS, "ISSUING_STATE_MATCHES_SESSION_COUNTRY"
        else:
            result, reason = CheckResult.REVIEW, "ISSUING_STATE_DIFFERS_FROM_SESSION_COUNTRY"
        return CheckEvidence(result, (reason,), check_type="ISSUING_COUNTRY", details=details)

    def _store_fields(self, db: Session, record: KYCSession, document: IdentityDocument, extracted) -> None:
        db.execute(sa.delete(DocumentField).where(DocumentField.organization_id == record.organization_id,
                                                  DocumentField.session_id == record.id,
                                                  DocumentField.document_id == document.id))
        for item in extracted.fields:
            context = f"field/{record.organization_id}/{record.id}/{document.id}/{item.field}"
            raw, version = self.cipher.seal(item.raw_value, context + "/raw") if item.raw_value else (None, None)
            normalized, version_n = (self.cipher.seal(item.normalized_value, context + "/normalized")
                                     if item.normalized_value else (None, None))
            db.add(DocumentField(organization_id=record.organization_id, session_id=record.id, document_id=document.id,
                                 field_name=item.field, raw_value_ciphertext=raw, normalized_value_ciphertext=normalized,
                                 key_version=version or version_n, confidence=item.confidence,
                                 bounding_box=list(item.bbox) if item.bbox else None, side=item.side,
                                 source=item.source, flags=list(item.flags)))

    def _recapture(self, db: Session, record: KYCSession, tenant: TenantContext, document: IdentityDocument | None,
                   images: dict[str, DocumentImage], request_id: UUID, reasons: tuple[str, ...],
                   classifications: dict | None = None) -> ProcessingOutcome:
        if document is not None:
            db.add(DocumentCheck(organization_id=record.organization_id, session_id=record.id, document_id=document.id,
                                 check_type="DOCUMENT_PROCESSING", result=CheckResult.FAIL,
                                 evidence_metadata={"outcome": "RECAPTURE", "reason_codes": list(reasons),
                                                    "sides": {side: {"type": item.document_type.value, "side": item.document_side,
                                                                     "confidence": item.confidence}
                                                              for side, item in (classifications or {}).items()}}))
        # Stale captures must not satisfy the next attempt; their ciphertext goes in the orphan sweep.
        for image in images.values():
            db.delete(image)
        db.flush()
        apply_event(db, record, tenant, Event.RECAPTURE_REQUIRED, request_id)
        db.add(AuditLog(organization_id=tenant.organization_id, session_id=record.id, actor_id=tenant.actor_id,
                        action="DOCUMENT_RECAPTURE_REQUESTED", request_id=request_id,
                        from_status=SessionStatus.DOCUMENT_PROCESSING.value, to_status=record.status.value,
                        reason_codes=list(reasons), event_metadata={"version": record.version}))
        db.flush()
        return ProcessingOutcome("RECAPTURE", reasons)


def pending_sessions(factory: sessionmaker, organization_id: UUID, unclaimed: bool = False,
                     limit: int | None = None) -> list[UUID]:
    """Sessions waiting for document processing, oldest first. unclaimed=True skips sessions another
    worker is processing right now (their rows are locked), so parallel workers never queue on one."""
    with factory() as db, db.begin():
        set_tenant(db, organization_id)
        query = (sa.select(KYCSession.id).where(KYCSession.organization_id == organization_id,
                                                KYCSession.status == SessionStatus.DOCUMENT_PROCESSING)
                 .order_by(KYCSession.updated_at).limit(limit))
        return list(db.scalars(query.with_for_update(skip_locked=True) if unclaimed else query))
