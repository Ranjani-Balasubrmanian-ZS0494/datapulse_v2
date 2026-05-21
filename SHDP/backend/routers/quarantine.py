"""
routers/quarantine.py
---------------------
Endpoints for managing quarantined data rows.
Engineers view, correct, and release quarantined rows.
Includes source-read and source-write endpoints for blob-backed corrections.
"""
import json
import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import Optional

from database import get_db
from models import Quarantine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/quarantine", tags=["quarantine"])


class QuarantineCorrection(BaseModel):
    corrected_value: str
    engineer_email:  str


def _serialize(q: Quarantine) -> dict:
    return {
        "id":              q.id,
        "incident_id":     q.incident_id,
        "pipeline_name":   q.pipeline_name,
        "row_index":       q.row_index,
        "raw_value":       q.raw_value,
        "issue_type":      q.issue_type,
        "field_name":      q.field_name,
        "suggested_fix":   q.suggested_fix,
        "corrected_value": q.corrected_value,
        "status":          q.status,
        "created_at":      q.created_at.isoformat() if q.created_at else None,
        "updated_at":      q.updated_at.isoformat() if q.updated_at else None,
    }


@router.get("")
def list_quarantine(
    status: Optional[str] = None,
    incident_id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    q = db.query(Quarantine)
    if status:
        q = q.filter(Quarantine.status == status)
    if incident_id:
        q = q.filter(Quarantine.incident_id == incident_id)
    rows = q.order_by(Quarantine.created_at.desc()).all()
    return [_serialize(r) for r in rows]


@router.get("/{quarantine_id}")
def get_quarantine(quarantine_id: str, db: Session = Depends(get_db)):
    row = db.query(Quarantine).filter(Quarantine.id == quarantine_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Quarantine record not found")
    return _serialize(row)


@router.put("/{quarantine_id}")
def correct_quarantine(
    quarantine_id: str,
    body: QuarantineCorrection,
    db: Session = Depends(get_db),
):
    row = db.query(Quarantine).filter(Quarantine.id == quarantine_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Quarantine record not found")

    row.corrected_value = body.corrected_value
    row.status          = "corrected"
    row.updated_at      = datetime.now(timezone.utc)
    db.commit()
    return _serialize(row)


@router.post("/{quarantine_id}/release", status_code=200)
def release_quarantine(quarantine_id: str, db: Session = Depends(get_db)):
    row = db.query(Quarantine).filter(Quarantine.id == quarantine_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Quarantine record not found")
    if row.status not in ("corrected", "pending"):
        raise HTTPException(status_code=400, detail=f"Cannot release row with status '{row.status}'")

    row.status     = "released"
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": "released", "quarantine_id": quarantine_id}


@router.post("/{quarantine_id}/reject", status_code=200)
def reject_quarantine(quarantine_id: str, db: Session = Depends(get_db)):
    row = db.query(Quarantine).filter(Quarantine.id == quarantine_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Quarantine record not found")

    row.status     = "rejected"
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": "rejected", "quarantine_id": quarantine_id}


# ── Blob source integration ────────────────────────────────────────────────────

def _get_blob_client(storage_account: str):
    """Return an authenticated BlobServiceClient using the ADF service principal."""
    from azure.identity import ClientSecretCredential
    from azure.storage.blob import BlobServiceClient
    from config import settings

    credential = ClientSecretCredential(
        tenant_id=settings.AZURE_TENANT_ID,
        client_id=settings.AZURE_CLIENT_ID,
        client_secret=settings.AZURE_CLIENT_SECRET,
    )
    return BlobServiceClient(
        account_url=f"https://{storage_account}.blob.core.windows.net",
        credential=credential,
    )


@router.get("/{quarantine_id}/fetch-source")
def fetch_source_row(quarantine_id: str, db: Session = Depends(get_db)):
    """
    Read the actual bad row from Azure Blob Storage.
    Returns the header line, the raw bad row, and surrounding context.
    """
    row = db.query(Quarantine).filter(Quarantine.id == quarantine_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Quarantine record not found")

    try:
        raw_meta   = json.loads(row.raw_value or "{}")
        file_name  = raw_meta.get("source_file", "")
        row_index  = row.row_index  # 1-based line number as reported by ADF

        from adf_client import get_blob_source_info
        blob_info = get_blob_source_info(row.pipeline_name or "")
        if not blob_info or not blob_info.get("storage_account"):
            raise HTTPException(
                status_code=503,
                detail="Could not resolve blob storage from ADF pipeline definition.",
            )

        storage_account = blob_info["storage_account"]
        container       = blob_info["container"]
        blob_name       = file_name or blob_info.get("file_path", "")

        logger.info(
            f"[fetch-source] account={storage_account} container={container} "
            f"blob={blob_name} row={row_index}"
        )

        svc     = _get_blob_client(storage_account)
        content = (
            svc.get_blob_client(container=container, blob=blob_name)
               .download_blob()
               .readall()
               .decode("utf-8", errors="replace")
        )
        lines = content.splitlines()

        header   = lines[0] if lines else ""
        # ADF row numbers are 1-based including the header line
        raw_row  = lines[row_index - 1] if row_index and row_index <= len(lines) else None
        # One row before and after for context
        prev_row = lines[row_index - 2] if row_index and row_index > 1 else None
        next_row = lines[row_index]     if row_index and row_index < len(lines) else None

        return {
            "storage_account": storage_account,
            "container":       container,
            "file":            blob_name,
            "total_lines":     len(lines),
            "row_number":      row_index,
            "header":          header,
            "prev_row":        prev_row,
            "raw_row":         raw_row,
            "next_row":        next_row,
        }

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"fetch_source_row failed: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/{quarantine_id}/apply-correction")
def apply_correction_to_source(quarantine_id: str, db: Session = Depends(get_db)):
    """
    Write the engineer's corrected row back to Azure Blob Storage.

    Steps:
      1. Download source file from blob
      2. Replace the bad line at row_index with corrected_value
      3. Upload fixed file (overwrite)
      4. Mark quarantine record as 'released'

    Requires the record to already have a corrected_value (call PUT first).
    """
    row = db.query(Quarantine).filter(Quarantine.id == quarantine_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Quarantine record not found")
    if not row.corrected_value:
        raise HTTPException(
            status_code=400,
            detail="No corrected value set. Call PUT /quarantine/{id} with corrected_value first.",
        )
    if row.status not in ("corrected", "pending"):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot apply correction to a row with status '{row.status}'.",
        )

    try:
        raw_meta  = json.loads(row.raw_value or "{}")
        file_name = raw_meta.get("source_file", "")
        row_index = row.row_index

        from adf_client import get_blob_source_info
        blob_info = get_blob_source_info(row.pipeline_name or "")
        if not blob_info or not blob_info.get("storage_account"):
            raise HTTPException(
                status_code=503,
                detail="Could not resolve blob storage from ADF pipeline definition.",
            )

        storage_account = blob_info["storage_account"]
        container       = blob_info["container"]
        blob_name       = file_name or blob_info.get("file_path", "")

        svc  = _get_blob_client(storage_account)
        blob = svc.get_blob_client(container=container, blob=blob_name)

        content = blob.download_blob().readall().decode("utf-8", errors="replace")
        lines   = content.splitlines()

        if row_index and 0 < row_index <= len(lines):
            original = lines[row_index - 1]
            lines[row_index - 1] = row.corrected_value
            logger.info(
                f"[apply-correction] row {row_index}: "
                f"{original!r} → {row.corrected_value!r}"
            )
        else:
            raise HTTPException(
                status_code=400,
                detail=f"row_index {row_index} is out of range (file has {len(lines)} lines).",
            )

        fixed_bytes = "\n".join(lines).encode("utf-8")
        blob.upload_blob(fixed_bytes, overwrite=True)
        logger.info(f"[apply-correction] uploaded fixed file '{blob_name}' to '{container}'")

        row.status     = "released"
        row.updated_at = datetime.now(timezone.utc)
        db.commit()

        return {
            "status":    "released",
            "message":   f"Row {row_index} corrected in '{blob_name}' and uploaded.",
            "file":      blob_name,
            "container": container,
        }

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"apply_correction_to_source failed: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))
