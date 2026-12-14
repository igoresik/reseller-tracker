import csv
import io
import unittest

from export import euros, safe, sales_csv

LABELS = {"pending": "To pack", "delivered": "Delivered", "returned": "Returned"}


def sold(**changes):
    row = {
        "title": "Levi's 501", "brand": "Levi's", "size": "W32", "platform": "Depop",
        "created_at": "2026-11-02 10:00:00", "updated_at": "2026-11-09 18:30:00",
        "cost_cents": 1200, "sale_cents": 4000, "sale_fee_cents": 400, "shipping_cents": 350,
        "status": "delivered", "carrier": "An Post", "tracking_number": "EI123",
    }
    return {**row, **changes}


def rows(text):
    return list(csv.reader(io.StringIO(text)))


class SalesCsvTest(unittest.TestCase):
    def test_one_sale_in_euros_with_the_profit_worked_out(self):
        header, row = rows(sales_csv([sold()], LABELS))
        self.assertEqual(header[0], "Title")
        values = dict(zip(header, row))
        self.assertEqual(values["You paid"], "12.00")
        self.assertEqual(values["Sold for"], "40.00")
        self.assertEqual(values["Platform fee"], "4.00")
        self.assertEqual(values["Shipping"], "3.50")
        self.assertEqual(values["Profit"], "20.50")
        self.assertEqual(values["Status"], "Delivered")
        self.assertEqual(values["Listed"], "2026-11-02")
        self.assertEqual(values["Last updated"], "2026-11-09")

    def test_a_returned_parcel_only_loses_the_shipping(self):
        values = dict(zip(*rows(sales_csv([sold(status="returned")], LABELS))))
        self.assertEqual(values["Profit"], "-3.50")

    def test_commas_and_quotes_in_a_title_survive(self):
        text = sales_csv([sold(title='Jeans, "vintage"')], LABELS)
        self.assertEqual(rows(text)[1][0], 'Jeans, "vintage"')

    def test_no_sales_is_just_the_header(self):
        self.assertEqual(len(rows(sales_csv([], LABELS))), 1)

    def test_missing_brand_and_tracking_are_blank(self):
        row = rows(sales_csv([sold(brand=None, size=None, carrier=None, tracking_number=None)], LABELS))[1]
        self.assertEqual([row[1], row[2], row[12], row[13]], ["", "", "", ""])


class HelpersTest(unittest.TestCase):
    def test_euros(self):
        self.assertEqual([euros(0), euros(5), euros(1999), euros(-350)], ["0.00", "0.05", "19.99", "-3.50"])

    def test_a_cell_that_looks_like_a_formula_is_defused(self):
        self.assertEqual(safe("=SUM(A1)"), "'=SUM(A1)")
        self.assertEqual(safe("@cmd"), "'@cmd")
        self.assertEqual(safe("Nike fleece"), "Nike fleece")
        self.assertEqual(safe(None), "")


if __name__ == "__main__":
    unittest.main()
