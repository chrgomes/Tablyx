"""Cloud printer endpoints. The printer polls Tablyx over HTTPS; nothing connects into the restaurant.

Star CloudPRNT (mC-Print, TSP100IV, TSP650II with IFBD-HI01X, ...):
  POST   /print/star   poll with status JSON  ->  {"jobReady": bool, "mediaTypes": [...], "jobToken": id}
  GET    /print/star?type=text/plain&token=id  ->  the job
  DELETE /print/star?code=200%20OK&token=id    ->  job result ("2xx" = printed)

Epson Server Direct Print (TM-m30, TM-T88 with ePOS, ...), form-encoded POSTs to /print/epson:
  ConnectionType=GetRequest   ->  PrintRequestInfo XML with one job, or an empty body when idle
  ConnectionType=SetResponse  ->  ResponseFile=PrintResponseInfo XML with the job's result

Both authenticate with HTTP Basic auth: user name = printer id, password = the printer's secret.
"""
import base64
import hmac
import uuid
from datetime import timedelta

import defusedxml.ElementTree as SafeET
from fastapi import APIRouter, Body, Depends, Form, Request, Response
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from app.core.db import get_db, set_tenant
from app.core.deps import utcnow
from app.core.errors import AppError, Forbidden, Unauthorized
from app.core.security import sha256_hex
from app.models import KitchenPrinter, PrintJob
from app.models.enums import PrinterProtocol, PrintJobStatus
from app.modules.kitchen import printing

router = APIRouter(tags=["cloud printers"])
STALE_CLAIM = timedelta(seconds=90)  # a job handed out but never confirmed is offered again
MAX_ATTEMPTS = 3


def _unauthorized() -> Unauthorized:
    return Unauthorized("Printer authentication failed", code="printer_auth")


def printer_auth(request: Request, db: Session) -> KitchenPrinter:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "basic" or not value:
        raise _unauthorized()
    try:
        user, _, secret = base64.b64decode(value).decode().partition(":")
        printer_id = uuid.UUID(user.strip())
    except (ValueError, UnicodeDecodeError):
        raise _unauthorized() from None
    tenant_id = db.scalar(text("SELECT kitchen_printer_tenant(:p)"), {"p": printer_id})
    if tenant_id is None:
        sha256_hex(secret)  # similar timing whether or not the id exists
        raise _unauthorized()
    set_tenant(db, tenant_id)
    printer = db.get(KitchenPrinter, printer_id)
    if printer is None or not hmac.compare_digest(printer.secret_hash, sha256_hex(secret)):
        raise _unauthorized()
    if not printer.is_active:
        raise Forbidden("Printer is disabled", code="printer_disabled")
    printer.last_poll_at = utcnow()
    return printer


def next_job(db: Session, printer: KitchenPrinter, *, claim: bool) -> PrintJob | None:
    """Oldest queued job (or one handed out but never confirmed); optionally mark it printing."""
    stale = utcnow() - STALE_CLAIM
    q = (select(PrintJob).where(PrintJob.printer_id == printer.id, or_(
        PrintJob.status == PrintJobStatus.QUEUED,
        (PrintJob.status == PrintJobStatus.PRINTING) & (PrintJob.claimed_at < stale)))
        .order_by(PrintJob.created_at).limit(1))
    if claim:
        q = q.with_for_update(skip_locked=True)
    for job in db.scalars(q):
        if job.attempts >= MAX_ATTEMPTS:
            job.status, job.finished_at, job.result = PrintJobStatus.FAILED, utcnow(), "No confirmation from printer"
            db.flush()
            return next_job(db, printer, claim=claim)
        if claim:
            job.status, job.claimed_at, job.attempts = PrintJobStatus.PRINTING, utcnow(), job.attempts + 1
        return job
    return None


def finish(job: PrintJob, ok: bool, result: str) -> None:
    job.result = result[:200]
    if ok:
        job.status, job.finished_at = PrintJobStatus.DONE, utcnow()
    elif job.attempts >= MAX_ATTEMPTS:
        job.status, job.finished_at = PrintJobStatus.FAILED, utcnow()
    else:
        job.status = PrintJobStatus.QUEUED  # try again on the next poll


def _job_by_token(db: Session, printer: KitchenPrinter, token: str | None) -> PrintJob | None:
    if token:
        try:
            job = db.get(PrintJob, uuid.UUID(token))
        except ValueError:
            return None
        return job if job is not None and job.printer_id == printer.id else None
    # Older firmware sends no token: the job it was given is the latest one in flight.
    return db.scalar(select(PrintJob).where(PrintJob.printer_id == printer.id,
                                            PrintJob.status == PrintJobStatus.PRINTING)
                     .order_by(PrintJob.claimed_at.desc()).limit(1))


def _require(printer: KitchenPrinter, protocol: PrinterProtocol) -> None:
    if printer.protocol != protocol:
        raise AppError("This printer is set up for a different protocol", code="wrong_protocol")


# ---------- Star CloudPRNT ----------
@router.post("/print/star")
def star_poll(request: Request, status: dict | None = Body(default=None), db: Session = Depends(get_db)):
    status = status or {}
    printer = printer_auth(request, db)
    _require(printer, PrinterProtocol.STAR_CLOUDPRNT)
    printer.last_status = str(status.get("statusCode", "")).replace("%20", " ")[:200] or None
    printer.device_mac = str(status.get("printerMAC", ""))[:40] or printer.device_mac
    job = None if status.get("printingInProgress") else next_job(db, printer, claim=False)
    db.commit()
    if job is None:
        return {"jobReady": False}
    return {"jobReady": True, "mediaTypes": ["text/plain"], "jobToken": str(job.id)}


@router.get("/print/star")
def star_fetch(request: Request, token: str | None = None, type: str = "text/plain",  # noqa: A002
               db: Session = Depends(get_db)):
    printer = printer_auth(request, db)
    _require(printer, PrinterProtocol.STAR_CLOUDPRNT)
    if type != "text/plain":
        raise AppError("Unsupported media type", code="media_type")
    if token:
        job = _job_by_token(db, printer, token)
        if job is None or job.status not in (PrintJobStatus.QUEUED, PrintJobStatus.PRINTING):
            job = None
        elif job.status == PrintJobStatus.QUEUED:
            job.status, job.claimed_at, job.attempts = PrintJobStatus.PRINTING, utcnow(), job.attempts + 1
    else:
        job = next_job(db, printer, claim=True)
    if job is None:
        db.commit()
        return Response(status_code=404)
    body = printing.to_text(job.document, printer.paper_width_mm)
    db.commit()
    return Response(body.encode("utf-8"), media_type="text/plain; charset=utf-8")


@router.delete("/print/star")
def star_result(request: Request, code: str = "", token: str | None = None, db: Session = Depends(get_db)):
    printer = printer_auth(request, db)
    _require(printer, PrinterProtocol.STAR_CLOUDPRNT)
    job = _job_by_token(db, printer, token)
    if job is not None and job.status == PrintJobStatus.PRINTING:
        finish(job, code.strip().startswith("2"), code or "no code")
    db.commit()
    return Response(status_code=200)


# ---------- Epson Server Direct Print ----------
EMPTY = Response(content=b"", media_type="text/xml; charset=utf-8")


@router.post("/print/epson")
def epson(request: Request, kind: str = Form(default="", alias="ConnectionType"),
          response_file: str = Form(default="", alias="ResponseFile"), db: Session = Depends(get_db)):
    printer = printer_auth(request, db)
    _require(printer, PrinterProtocol.EPSON_SDP)
    if kind == "SetResponse":
        _epson_results(db, printer, response_file)
        db.commit()
        return EMPTY
    if kind != "GetRequest":
        raise AppError("Unknown ConnectionType", code="validation_error")
    printer.last_status = "polling"
    job = next_job(db, printer, claim=True)
    if job is None:
        db.commit()
        return EMPTY
    body = printing.epson_request(str(job.id), job.document, printer.paper_width_mm)
    db.commit()
    return Response(body.encode("utf-8"), media_type="text/xml; charset=utf-8")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _epson_results(db: Session, printer: KitchenPrinter, xml: str) -> None:
    """PrintResponseInfo holds one ePOSPrint element per job: its printjobid and a response element."""
    if not xml.strip():
        return
    try:
        root = SafeET.fromstring(xml)
    except Exception:  # noqa: BLE001 - malformed report from the printer: ignore, the job is retried
        return
    for node in root.iter():
        if _local(node.tag) != "ePOSPrint":
            continue
        job_id, success, code, status = None, False, "", ""
        for el in node.iter():
            name = _local(el.tag)
            if name == "printjobid":
                job_id = (el.text or "").strip()
            elif name == "response":
                success = el.get("success", "").lower() == "true"
                code, status = el.get("code", ""), el.get("status", "")
        job = _job_by_token(db, printer, job_id) if job_id else None
        if job is not None and job.status == PrintJobStatus.PRINTING:
            finish(job, success, "OK" if success else f"{code or 'error'} (status {status})")
        printer.last_status = "OK" if success else (code or "error")
