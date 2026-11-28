"""PO workflow: who may see, edit, submit, approve and reject — enforced on the server.

Status flow:
    DRAFT --submit--> SUBMITTED --approve--> APPROVED (final)
                          |
                          +--reject(reason)--> REJECTED --edit + resubmit--> SUBMITTED

Status codes:
    401  not logged in                       (app/auth.py: current_user)
    403  wrong role, or deciding your own PO (app/auth.py: require_*, decide() below)
    404  PO doesn't exist OR belongs to another creator and you can't see it
         (get_visible_po). 404 rather than 403 so a creator can't probe which
         PO ids exist.
    409  wrong status (editing a locked PO, second approve), duplicate PO number
    422  checks failed on submit
"""
import logging

from fastapi import HTTPException
from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    APPROVED,
    DRAFT,
    REJECTED,
    SUBMITTED,
    ActionHistory,
    LineItem,
    PurchaseOrder,
    User,
)
from app.services.checks import normalise, run_checks
from app.services.dates import show_date
from app.services.money import format_inr, paise_to_str

log = logging.getLogger("po-tool.workflow")
EDITABLE = (DRAFT, REJECTED)


# ---------- visibility ----------

def _can_view(user: User, po: PurchaseOrder) -> bool:
    if po.creator_id == user.id:
        return True
    # Approvers see other people's POs once they have been submitted (never their drafts).
    return user.is_approver and po.status != DRAFT


def get_visible_po(db: Session, user: User, po_id: int) -> PurchaseOrder:
    po = db.get(PurchaseOrder, po_id)
    if po is None or not _can_view(user, po):
        raise HTTPException(status_code=404, detail="PO not found.")
    return po


def list_pos(db: Session, user: User) -> list[PurchaseOrder]:
    conds = []
    if user.is_creator:
        conds.append(PurchaseOrder.creator_id == user.id)
    if user.is_approver:
        conds.append(PurchaseOrder.status != DRAFT)
    if not conds:
        return []
    return (
        db.query(PurchaseOrder)
        .filter(or_(*conds))
        .order_by(PurchaseOrder.updated_at.desc())
        .all()
    )


def po_number_exists(db: Session, number: str) -> bool:
    return db.query(PurchaseOrder.id).filter(PurchaseOrder.po_number == number.strip().upper()).first() is not None


# ---------- create / edit ----------

def _apply(po: PurchaseOrder, data: dict) -> None:
    po.po_number = data["po_number"]
    po.po_date = data["po_date"]
    po.vendor_name = data["vendor_name"]
    po.document_total_paise = data["document_total_paise"]
    po.line_items.clear()
    for i, it in enumerate(data["line_items"]):
        po.line_items.append(LineItem(position=i, **it))


def save_po(db: Session, user: User, payload: dict, po: PurchaseOrder | None = None,
            extraction: dict | None = None) -> tuple[PurchaseOrder, dict]:
    """Create a DRAFT (po=None) or edit an existing one. Saving is allowed with failing
    checks (so the creator can fix later); submitting is not."""
    if po is not None:
        if po.creator_id != user.id:
            raise HTTPException(status_code=404, detail="PO not found.")
        if po.status not in EDITABLE:
            raise HTTPException(status_code=409, detail=f"A {po.status} PO is locked and can't be edited.")
    data, parse_errors = normalise(payload)
    if po is None:
        po = PurchaseOrder(creator_id=user.id, status=DRAFT)
        if extraction:
            po.extraction_method = extraction.get("method", "manual")
            po.extraction_note = extraction.get("note")
            po.pdf_key = extraction.get("pdf_key")
            po.pdf_filename = extraction.get("pdf_filename")
        db.add(po)
    _apply(po, data)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if "po_number" in str(exc.orig).lower() or "uq_po_number" in str(exc.orig).lower():
            # Don't reveal whose PO it is or anything about it.
            raise HTTPException(status_code=409, detail=f"PO number {data['po_number']} already exists.")
        raise
    db.refresh(po)
    return po, run_checks(data, parse_errors)


# ---------- transitions ----------

def _history(db: Session, po_id: int, user: User, action: str, frm: str, to: str, remark=None):
    db.add(ActionHistory(po_id=po_id, user_id=user.id, action=action,
                         from_status=frm, to_status=to, remark=remark))


def stored_checks(po: PurchaseOrder) -> dict:
    data = {
        "po_number": po.po_number,
        "po_date": po.po_date,
        "vendor_name": po.vendor_name,
        "document_total_paise": po.document_total_paise,
        "line_items": [
            {"quantity": li.quantity, "unit_price_paise": li.unit_price_paise,
             "line_total_paise": li.line_total_paise}
            for li in po.line_items
        ],
    }
    return run_checks(data)


def submit(db: Session, user: User, po_id: int) -> PurchaseOrder:
    po = get_visible_po(db, user, po_id)
    if po.creator_id != user.id:
        raise HTTPException(status_code=403, detail="Only the PO's creator can submit it.")
    if po.status not in EDITABLE:
        raise HTTPException(status_code=409, detail=f"A {po.status} PO can't be submitted.")
    result = stored_checks(po)  # re-run on the server, whatever the browser sent
    if not result["ok"]:
        raise HTTPException(status_code=422, detail={"message": "Fix the highlighted fields first.",
                                                     "errors": result["errors"]})
    frm = po.status
    # Conditional update: only moves if still DRAFT/REJECTED at this instant.
    res = db.execute(
        update(PurchaseOrder)
        .where(PurchaseOrder.id == po.id, PurchaseOrder.status.in_(EDITABLE),
               PurchaseOrder.creator_id == user.id)
        .values(status=SUBMITTED)
    )
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="This PO changed status meanwhile. Reload and retry.")
    _history(db, po.id, user, "RESUBMIT" if frm == REJECTED else "SUBMIT", frm, SUBMITTED)
    db.commit()
    log.info("PO %s submitted by %s", po.id, user.username)
    db.refresh(po)
    return po


def decide(db: Session, user: User, po_id: int, approve: bool, reason: str | None) -> PurchaseOrder:
    """Caller has already passed require_approver (403 for non-approvers)."""
    po = db.get(PurchaseOrder, po_id)
    if po is None:
        raise HTTPException(status_code=404, detail="PO not found.")
    if po.creator_id == user.id:
        raise HTTPException(status_code=403, detail="You can't approve or reject a PO you created.")
    reason = (reason or "").strip()
    if not approve and not reason:
        raise HTTPException(status_code=400, detail="A reason is required to reject.")
    if po.status != SUBMITTED:
        raise HTTPException(status_code=409, detail=f"Only SUBMITTED POs can be decided; this one is {po.status}.")
    new_status = APPROVED if approve else REJECTED
    # Atomic: two clicks at once -> only one UPDATE matches status='SUBMITTED'.
    res = db.execute(
        update(PurchaseOrder)
        .where(PurchaseOrder.id == po.id, PurchaseOrder.status == SUBMITTED,
               PurchaseOrder.creator_id != user.id)
        .values(status=new_status)
    )
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="This PO was already decided.")
    _history(db, po.id, user, "APPROVE" if approve else "REJECT", SUBMITTED, new_status,
             reason or None)
    db.commit()
    log.info("PO %s %s by %s", po.id, new_status, user.username)
    db.refresh(po)
    return po


# ---------- output ----------

def po_to_dict(po: PurchaseOrder, viewer: User, with_checks: bool = True) -> dict:
    d = {
        "id": po.id,
        "po_number": po.po_number,
        "po_date": po.po_date.isoformat() if po.po_date else None,
        "po_date_display": show_date(po.po_date),
        "vendor_name": po.vendor_name,
        "document_total": paise_to_str(po.document_total_paise),
        "document_total_display": format_inr(po.document_total_paise),
        "status": po.status,
        "creator": po.creator.display_name,
        "is_mine": po.creator_id == viewer.id,
        "extraction_method": po.extraction_method,
        "extraction_note": po.extraction_note,
        "has_pdf": bool(po.pdf_key),
        "pdf_filename": po.pdf_filename,
        "updated_at": po.updated_at.isoformat() if po.updated_at else None,
        "line_items": [
            {"sku": li.sku, "description": li.description,
             "quantity": li.quantity,
             "unit_price": paise_to_str(li.unit_price_paise),
             "line_total": paise_to_str(li.line_total_paise)}
            for li in po.line_items
        ],
        "history": [
            {"action": h.action, "by": h.user.display_name, "from": h.from_status,
             "to": h.to_status, "remark": h.remark,
             "at": h.created_at.isoformat() if h.created_at else None}
            for h in po.history
        ],
        "can": {
            "edit": po.creator_id == viewer.id and po.status in EDITABLE,
            "submit": po.creator_id == viewer.id and po.status in EDITABLE,
            "decide": viewer.is_approver and po.creator_id != viewer.id and po.status == SUBMITTED,
        },
    }
    if with_checks:
        c = stored_checks(po)
        c["calculated_total_display"] = format_inr(c["calculated_total_paise"])
        d["checks"] = c
    return d
