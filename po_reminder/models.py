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
