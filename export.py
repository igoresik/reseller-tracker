import csv
import io

import db
from finance import sale_profit_cents

COLUMNS = (
    "Title", "Brand", "Size", "Platform", "Listed", "Last updated", "You paid", "Sold for",
    "Platform fee", "Shipping", "Profit", "Status", "Carrier", "Tracking number",
)


def euros(cents):
    return f"{'-' if cents < 0 else ''}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def safe(text):
    """A spreadsheet runs a cell that starts with = + - @ as a formula; a leading quote stops that."""
    text = text or ""
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def sales_csv(sold, status_labels):
    """Every sold listing as CSV text, amounts in euros, ready to open in a spreadsheet."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for row in sold:
        writer.writerow([
            safe(row["title"]), safe(row["brand"]), safe(row["size"]), row["platform"],
            db.local_date(row["created_at"]).isoformat(), db.local_date(row["updated_at"]).isoformat(),
            euros(row["cost_cents"]), euros(row["sale_cents"]), euros(row["sale_fee_cents"]),
            euros(row["shipping_cents"]), euros(sale_profit_cents(row)),
            status_labels[row["status"]], safe(row["carrier"]), safe(row["tracking_number"]),
        ])
    return out.getvalue()
