"""JSON API. Every route depends on current_user (401) and, where needed, a role (403).
The HTML pages call these same routes, so the UI has no extra powers."""
import logging

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import authenticate, current_user, require_approver, require_creator
from app.db import get_db
from app.models import User
from app.services import parser, storage
from app.services import workflow as wf

log = logging.getLogger("po-tool.api")
router = APIRouter(prefix="/api")


class LoginIn(BaseModel):
    username: str
    password: str


class RejectIn(BaseModel):
    reason: str | None = None


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    user = authenticate(db, body.username, body.password)
    if user is None:
        log.info("Failed login for %r", body.username)
        raise HTTPException(status_code=401, detail="Wrong username or password.")
    request.session.clear()
    request.session["uid"] = user.id
    log.info("Login %s", user.username)
    return _me(user)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


def _me(user: User) -> dict:
    return {"username": user.username, "name": user.display_name,
            "is_creator": user.is_creator, "is_approver": user.is_approver}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return _me(user)


@router.get("/pos")
def list_pos(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [wf.po_to_dict(po, user, with_checks=False) for po in wf.list_pos(db, user)]


@router.post("/pos", status_code=201)
def create_po(payload: dict, user: User = Depends(require_creator), db: Session = Depends(get_db)):
    po, checks = wf.save_po(db, user, payload)
    return {"po": wf.po_to_dict(po, user), "checks": checks}


MAX_PDF_BYTES = 5 * 1024 * 1024


@router.post("/pos/upload", status_code=201)
async def upload_po(file: UploadFile = File(...), user: User = Depends(require_creator),
                    db: Session = Depends(get_db)):
    """Upload a PO PDF -> store it -> read it -> create a DRAFT for review."""
    data = await file.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail="The PDF is larger than 5 MB.")
    if not data.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="That file isn't a PDF.")

    result = parser.read_po(data)
    fields = result["fields"] or {}
    payload = {
        "po_number": fields.get("po_number"),
        "po_date": fields.get("po_date"),
        "vendor_name": fields.get("vendor_name"),
        "document_total": fields.get("document_total"),
        "line_items": fields.get("line_items") or [],
    }
    # Duplicate check before storing anything (the DB constraint is still the real guard).
    if payload["po_number"] and wf.po_number_exists(db, payload["po_number"]):
        raise HTTPException(status_code=409, detail=f"PO number {payload['po_number'].upper()} already exists.")

    key = storage.make_key(file.filename)
    storage.upload_pdf(key, data)
    try:
        po, checks = wf.save_po(db, user, payload, extraction={
            "method": result["method"], "note": result["note"],
            "pdf_key": key, "pdf_filename": file.filename,
        })
    except HTTPException:
        storage.delete_pdf(key)  # don't leave an orphan file if the DB refused it
        raise
    log.info("Upload by %s: %s -> PO %s via %s", user.username, file.filename, po.id, result["method"])
    return {"po": wf.po_to_dict(po, user), "checks": checks, "extraction": {
        "method": result["method"], "note": result["note"], "quality": result["quality"]}}


@router.get("/pos/{po_id}/pdf")
def open_pdf(po_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    po = wf.get_visible_po(db, user, po_id)  # same visibility rule as the PO itself
    if not po.pdf_key:
        raise HTTPException(status_code=404, detail="This PO has no PDF attached.")
    return RedirectResponse(storage.signed_url(po.pdf_key), status_code=302)


@router.get("/pos/{po_id}")
def get_po(po_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return wf.po_to_dict(wf.get_visible_po(db, user, po_id), user)


@router.put("/pos/{po_id}")
def edit_po(po_id: int, payload: dict, user: User = Depends(require_creator),
            db: Session = Depends(get_db)):
    po = wf.get_visible_po(db, user, po_id)
    po, checks = wf.save_po(db, user, payload, po=po)
    return {"po": wf.po_to_dict(po, user), "checks": checks}


@router.post("/pos/{po_id}/submit")
def submit_po(po_id: int, user: User = Depends(require_creator), db: Session = Depends(get_db)):
    return wf.po_to_dict(wf.submit(db, user, po_id), user)


@router.post("/pos/{po_id}/approve")
def approve_po(po_id: int, user: User = Depends(require_approver), db: Session = Depends(get_db)):
    return wf.po_to_dict(wf.decide(db, user, po_id, approve=True, reason=None), user)


@router.post("/pos/{po_id}/reject")
def reject_po(po_id: int, body: RejectIn | None = None, user: User = Depends(require_approver),
              db: Session = Depends(get_db)):
    return wf.po_to_dict(wf.decide(db, user, po_id, approve=False,
                                   reason=body.reason if body else None), user)
