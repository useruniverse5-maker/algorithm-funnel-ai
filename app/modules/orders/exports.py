import csv
from datetime import date, datetime, time, timezone
import io
from typing import Any
from app.core.tenant_context import tenant_transaction

ALLOWED_SORT_KEYS = {
    "date_desc",
    "date_asc",
    "total_desc",
    "total_asc",
    "customer_asc",
    "status_asc",
}

VALID_PAYMENT_STATUSES = {"unpaid", "pending", "paid", "refunded", "failed"}
VALID_ORDER_STATUSES = {"pending", "confirmed", "packed", "shipped", "delivered", "canceled"}

SALES_AND_PAYMENTS_SQL = """
    SELECT
        o.order_number,
        to_char(o.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS order_date_utc,
        o.channel,
        o.customer_name,
        o.customer_email,
        o.customer_phone,
        o.items_summary,
        o.subtotal_cents,
        o.shipping_cents,
        o.discount_cents,
        o.total_cents,
        o.currency,
        o.order_status,
        o.payment_status,
        COALESCE(p.provider, '') AS payment_method,
        COALESCE(p.external_payment_id, '') AS external_payment_id,
        COALESCE(to_char(p.paid_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI'), '') AS paid_at_utc,
        COALESCE(s.carrier, '') AS carrier,
        COALESCE(s.tracking_number, '') AS tracking_number,
        COALESCE(s.status, '') AS shipping_status,
        COALESCE(u.full_name, u.email, '') AS handled_by
    FROM orders o
    LEFT JOIN LATERAL (
        SELECT provider, external_payment_id, paid_at
        FROM payments
        WHERE order_id = o.id AND tenant_id = o.tenant_id
        ORDER BY CASE WHEN status = 'paid' THEN 0 ELSE 1 END, id DESC
        LIMIT 1
    ) p ON TRUE
    LEFT JOIN LATERAL (
        SELECT carrier, tracking_number, status
        FROM shipments
        WHERE order_id = o.id AND tenant_id = o.tenant_id
        ORDER BY id DESC
        LIMIT 1
    ) s ON TRUE
    LEFT JOIN users u ON u.id = o.assigned_user_id
    WHERE o.tenant_id = $1
      AND ($2::timestamptz IS NULL OR o.created_at >= $2::timestamptz)
      AND ($3::timestamptz IS NULL OR o.created_at <= $3::timestamptz)
      AND ($4::text IS NULL OR o.payment_status = $4::text)
      AND ($5::text IS NULL OR o.order_status = $5::text)
      AND ($6::text IS NULL OR o.channel = $6::text)
    ORDER BY
        CASE WHEN $7::text = 'date_asc' THEN o.created_at END ASC,
        CASE WHEN $7::text = 'date_desc' THEN o.created_at END DESC,
        CASE WHEN $7::text = 'total_desc' THEN o.total_cents END DESC,
        CASE WHEN $7::text = 'total_asc' THEN o.total_cents END ASC,
        CASE WHEN $7::text = 'customer_asc' THEN LOWER(o.customer_name) END ASC,
        CASE WHEN $7::text = 'status_asc' THEN o.payment_status END ASC,
        o.created_at DESC
    LIMIT $8::int;
"""


def _safe_csv_cell(value: Any) -> str:
    """Neutraliza CSV Formula Injection para proteger el Excel del contador."""
    s = "" if value is None else str(value)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _cents_to_decimal(cents: int | None) -> str:
    return f"{(int(cents or 0) / 100.0):.2f}"


def _parse_date_bounds(
    date_from: str, date_to: str
) -> tuple[datetime | None, datetime | None]:
    dt_from = None
    dt_to = None
    if date_from:
        try:
            d1 = date.fromisoformat(date_from.strip())
            dt_from = datetime.combine(d1, time.min, tzinfo=timezone.utc)
        except ValueError:
            pass
    if date_to:
        try:
            d2 = date.fromisoformat(date_to.strip())
            dt_to = datetime.combine(d2, time.max, tzinfo=timezone.utc)
        except ValueError:
            pass
    return dt_from, dt_to


async def query_sales_and_payments(
    tenant_id: str,
    date_from: str = "",
    date_to: str = "",
    payment_status: str = "",
    order_status: str = "",
    channel: str = "",
    sort_by: str = "date_desc",
    limit: int = 2000,
) -> list[dict]:
    clean_sort = sort_by if sort_by in ALLOWED_SORT_KEYS else "date_desc"
    dt_from, dt_to = _parse_date_bounds(date_from, date_to)
    clean_pay = payment_status if payment_status in VALID_PAYMENT_STATUSES else None
    clean_ord = order_status if order_status in VALID_ORDER_STATUSES else None
    clean_ch = channel.strip().lower()[:30] or None
    safe_limit = max(1, min(limit, 10_000))

    async with tenant_transaction(tenant_id) as conn:
        rows = await conn.fetch(
            SALES_AND_PAYMENTS_SQL,
            tenant_id,
            dt_from,
            dt_to,
            clean_pay,
            clean_ord,
            clean_ch,
            clean_sort,
            safe_limit,
        )
        return [dict(r) for r in rows]


def build_accountant_csv(rows: list[dict]) -> bytes:
    """Genera CSV en UTF-8 con BOM compatible directo con Excel."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Numero_Orden",
            "Fecha_Orden_UTC",
            "Fecha_Cobro_UTC",
            "Canal",
            "Cliente",
            "Email_Cliente",
            "Telefono_Cliente",
            "Detalle_Productos",
            "Subtotal",
            "Envio",
            "Descuento",
            "Total",
            "Moneda",
            "Estado_Cobro",
            "Metodo_Pago",
            "Referencia_Bancaria_o_Stripe",
            "Estado_Orden",
            "Paqueteria",
            "Numero_Guia",
            "Estado_Envio",
            "Atendido_Por",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                _safe_csv_cell(r["order_number"]),
                _safe_csv_cell(r["order_date_utc"]),
                _safe_csv_cell(r["paid_at_utc"]),
                _safe_csv_cell(r["channel"]),
                _safe_csv_cell(r["customer_name"]),
                _safe_csv_cell(r["customer_email"]),
                _safe_csv_cell(r["customer_phone"]),
                _safe_csv_cell(r["items_summary"]),
                _cents_to_decimal(r["subtotal_cents"]),
                _cents_to_decimal(r["shipping_cents"]),
                _cents_to_decimal(r["discount_cents"]),
                _cents_to_decimal(r["total_cents"]),
                _safe_csv_cell(r["currency"]),
                _safe_csv_cell(r["payment_status"]),
                _safe_csv_cell(r["payment_method"]),
                _safe_csv_cell(r["external_payment_id"]),
                _safe_csv_cell(r["order_status"]),
                _safe_csv_cell(r["carrier"]),
                _safe_csv_cell(r["tracking_number"]),
                _safe_csv_cell(r["shipping_status"]),
                _safe_csv_cell(r["handled_by"]),
            ]
        )
    return ("\ufeff" + buf.getvalue()).encode("utf-8")