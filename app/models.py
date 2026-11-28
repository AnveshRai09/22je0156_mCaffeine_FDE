"""Tables.

Money is stored as integer paise (BigInteger), never float.
Dates are stored as DATE (ISO) and shown as DD-MM-YYYY.
po_number has a UNIQUE constraint in the database itself (duplicate check).
action_history is append-only: no API route updates or deletes it.
"""
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

DRAFT, SUBMITTED, APPROVED, REJECTED = "DRAFT", "SUBMITTED", "APPROVED", "REJECTED"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(100), nullable=False)
    is_creator: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_approver: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (UniqueConstraint("po_number", name="uq_po_number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Nullable so a hand-entry draft can be saved before the number is typed;
    # Postgres UNIQUE allows many NULLs but never two equal numbers.
    po_number: Mapped[str | None] = mapped_column(String(50), nullable=True)
    po_date: Mapped["Date | None"] = mapped_column(Date, nullable=True)
    vendor_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    document_total_paise: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default=DRAFT, nullable=False, index=True)
    creator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    extraction_method: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)
    extraction_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    pdf_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    pdf_filename: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    creator: Mapped[User] = relationship(lazy="joined")
    line_items: Mapped[list["LineItem"]] = relationship(
        back_populates="po", cascade="all, delete-orphan", order_by="LineItem.position"
    )
    history: Mapped[list["ActionHistory"]] = relationship(
        back_populates="po", order_by="ActionHistory.id"
    )


class LineItem(Base):
    __tablename__ = "line_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    sku: Mapped[str | None] = mapped_column(String(50))
    description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[int | None] = mapped_column(Integer)
    unit_price_paise: Mapped[int | None] = mapped_column(BigInteger)
    line_total_paise: Mapped[int | None] = mapped_column(BigInteger)

    po: Mapped[PurchaseOrder] = relationship(back_populates="line_items")


class ActionHistory(Base):
    __tablename__ = "action_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)  # CREATE/SUBMIT/RESUBMIT/APPROVE/REJECT
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str] = mapped_column(String(20), nullable=False)
    remark: Mapped[str | None] = mapped_column(Text)
    # Server time from the database clock, not the browser.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    po: Mapped[PurchaseOrder] = relationship(back_populates="history")
    user: Mapped[User] = relationship(lazy="joined")
