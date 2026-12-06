from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


class ExtractionError(Exception):
    """Dokumen tidak bisa diekstrak / gagal validasi. PO tidak boleh dijadwalkan."""


@dataclass(frozen=True)
class PurchaseOrder:
    po_id: str
    vendor: str
    total: Decimal
    pickup_date: date
    source_file: str
    warnings: tuple[str, ...] = ()


@dataclass
class Payment:
    po_id: str
    vendor: str
    total: Decimal
    pickup_date: date
    raw_due: date            # pickup + N hari, sebelum penyesuaian
    pay_date: date           # tanggal bayar final
    adjustments: list[str] = field(default_factory=list)
    source_file: str = ""
    status: str = "scheduled"
    paid_at: str | None = None
    payment_ref: str | None = None
    payment_method: str | None = None
    notes: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class ReviewItem:
    id: int
    file_name: str
    source_path: str
    raw_text: str
    error_message: str
    extracted: dict
    status: str = "pending"   # "pending" | "resolved" | "dismissed"
    created_at: str = ""
    resolved_at: str | None = None


@dataclass
class Attachment:
    id: int
    po_id: str
    kind: str                 # "po_source" | "payment_proof"
    file_name: str
    file_path: str
    uploaded_at: str = ""


@dataclass
class AuditEntry:
    id: int
    entity_id: str
    action: str
    actor: str
    payload: dict
    created_at: str
