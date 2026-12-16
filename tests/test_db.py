import sqlite3
from contextlib import closing
from datetime import date, timedelta, timezone
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import db

# the tables as v0.1 created them, with euros stored as REAL and no last_event column
V01_SCHEMA = """
CREATE TABLE platforms (name TEXT PRIMARY KEY, fee_pct REAL NOT NULL DEFAULT 0, fee_fixed REAL NOT NULL DEFAULT 0);
INSERT INTO platforms VALUES ('Vinted', 0, 0), ('Depop', 10, 0), ('eBay', 12.8, 0.3), ('Etsy', 6.5, 0.2);
CREATE TABLE listings (id INTEGER PRIMARY KEY, title TEXT NOT NULL, brand TEXT, size TEXT,
    platform TEXT NOT NULL REFERENCES platforms(name), cost_price REAL NOT NULL, list_price REAL NOT NULL,
    sale_price REAL, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
INSERT INTO listings (id, title, platform, cost_price, list_price, sale_price, status)
    VALUES (1, 'Jeans', 'Depop', 10.1, 19.99, 18.7, 'sold'), (2, 'Jacket', 'Etsy', 35, 120, NULL, 'active');
CREATE TABLE shipments (id INTEGER PRIMARY KEY, listing_id INTEGER NOT NULL UNIQUE REFERENCES listings(id),
    carrier TEXT, tracking_number TEXT, shipping_cost REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending', updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
INSERT INTO shipments (id, listing_id, tracking_number, shipping_cost, status) VALUES (1, 1, 'AB123', 4.35, 'shipped');
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "tracker.db"
        patcher = patch.object(db, "DB_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.folder.cleanup)

    def test_upgrading_an_old_database_keeps_a_copy_of_it_first(self):
        db.init()
        db.add_listing("Coat", "", "", "Depop", 1500, 3000)
        db.mark_sold(1, 2500, 400)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("ALTER TABLE listings DROP COLUMN returned_shipping_cents")
        self.assertEqual(self.backups(), [])
        db.init()
        (copy,) = self.backups()
        with closing(sqlite3.connect(copy)) as old:  # the copy is the database as it was before the upgrade
            self.assertNotIn("returned_shipping_cents", [r[1] for r in old.execute("PRAGMA table_info(listings)")])
            self.assertEqual(old.execute("SELECT title, sale_cents FROM listings").fetchall(), [("Coat", 2500)])
        self.assertEqual(db.relisted_loss_cents(), 0)

    def test_no_copy_when_nothing_is_upgraded(self):
        db.init()  # a new database has nothing to lose
        db.add_listing("Coat", "", "", "Depop", 1500, 3000)
        db.init()  # already up to date
        self.assertEqual(self.backups(), [])

    def test_sales_without_a_saved_fee_get_a_copy_before_the_backfill(self):
        db.init()
        db.add_listing("Coat", "", "", "Depop", 1500, 3000)
        db.mark_sold(1, 2500, 400)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE listings SET sale_fee_cents = NULL")
        db.init()
        (copy,) = self.backups()
        with closing(sqlite3.connect(copy)) as old:
            self.assertIsNone(old.execute("SELECT sale_fee_cents FROM listings").fetchone()[0])
        self.assertIsNotNone(db.query("SELECT sale_fee_cents FROM listings")[0]["sale_fee_cents"])

    def test_backup_bytes_is_a_whole_working_database(self):
        db.init()
        db.add_listing("Coat", "", "", "Depop", 1500, 3000)
        data = db.backup_bytes()
        restored = Path(self.folder.name) / "restored.db"
        restored.write_bytes(data)
        with closing(sqlite3.connect(restored)) as conn:
            self.assertEqual(conn.execute("SELECT title, list_cents FROM listings").fetchall(), [("Coat", 3000)])
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def backups(self):
        return sorted(self.path.parent.glob("tracker.before-upgrade-*.db"))

    def test_relist_moves_a_returned_listing_back_to_active_and_keeps_the_loss(self):
        db.init()
        db.add_listing("Coat", "", "", "Depop", 1500, 3000)
        db.mark_sold(1, 2500, 400)
        db.relist(1)  # not returned yet: nothing happens
        self.assertEqual(db.active_listings(), [])
        db.update_shipment(1, "returned", "", "")
        db.relist(1)
        listing = db.active_listings()[0]
        self.assertEqual((listing["status"], listing["sale_cents"], listing["sale_fee_cents"]), ("active", None, None))
        self.assertEqual(db.shipments(), [])
        self.assertEqual(db.relisted_loss_cents(), 400)
        db.relist(1)  # twice changes nothing
        self.assertEqual(db.relisted_loss_cents(), 400)
        db.mark_sold(1, 2800, 450)  # it can be sold again
        again = db.shipments()[0]["id"]
        db.update_shipment(again, "returned", "", "")
        db.relist(again)
        self.assertEqual(db.relisted_loss_cents(), 850)

    def test_removing_a_relisted_listing_keeps_the_lost_shipping(self):
        db.init()
        db.add_listing("Coat", "", "", "Depop", 1500, 3000)
        db.mark_sold(1, 2500, 400)
        db.update_shipment(1, "returned", "", "")
        db.relist(1)
        db.delete_listing(1)
        self.assertEqual(db.active_listings(), [])
        self.assertEqual(db.relisted_loss_cents(), 400)
        db.add_listing("Hat", "", "", "Depop", 500, 1000)  # a plain listing leaves nothing behind
        db.delete_listing(db.active_listings()[0]["id"])
        self.assertEqual(db.relisted_loss_cents(), 400)

    def test_old_database_gets_the_returned_shipping_column(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executescript(V01_SCHEMA)
        db.init()
        self.assertEqual(db.relisted_loss_cents(), 0)

    def test_v01_database_moves_to_cents_without_losing_anything(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executescript(V01_SCHEMA)
        db.init()

        listing = db.query("SELECT * FROM listings WHERE id = 1")[0]
        self.assertEqual((listing["cost_cents"], listing["list_cents"], listing["sale_cents"]), (1010, 1999, 1870))
        self.assertIsNone(db.query("SELECT sale_cents FROM listings WHERE id = 2")[0]["sale_cents"])
        shipment = db.query("SELECT * FROM shipments")[0]
        self.assertEqual((shipment["shipping_cents"], shipment["status"], shipment["last_event"]), (435, "shipped", None))
        fees = {row["name"]: (row["fee_bps"], row["fee_fixed_cents"]) for row in db.query("SELECT * FROM platforms")}
        self.assertEqual(fees["eBay"], (1280, 30))
        self.assertEqual(fees["Etsy"], (650, 20))  # a platform the user added survives
        self.assertEqual(db.query("SELECT sale_fee_cents FROM listings WHERE id = 1")[0]["sale_fee_cents"], 187)
        self.assertEqual(db.query("PRAGMA user_version")[0]["user_version"], 3)
        self.assertEqual(db.query("PRAGMA foreign_key_check"), [])
        self.assertTrue(self.path.with_name("tracker.before-cents.db").exists())

        db.init()  # running again changes nothing
        self.assertEqual(db.query("SELECT COUNT(*) AS n FROM listings")[0]["n"], 2)

    def test_failed_migration_leaves_the_old_database_untouched(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executescript(V01_SCHEMA)
        with patch.object(db, "CENTS_COPY", db.CENTS_COPY + "INSERT INTO nowhere VALUES (1);"):
            with self.assertRaises(sqlite3.OperationalError):
                db.init()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            columns = [row[1] for row in conn.execute("PRAGMA table_info(listings)")]
            self.assertIn("cost_price", columns)
            self.assertEqual(conn.execute("SELECT list_price FROM listings WHERE id = 1").fetchone()[0], 19.99)

    def test_saved_times_show_on_the_local_calendar_day(self):
        lisbon_summer = timezone(timedelta(hours=1))
        self.assertEqual(db.local_date("2026-06-30 23:30:00", lisbon_summer), date(2026, 7, 1))

    def test_ebay_times_show_in_local_time(self):
        lisbon_summer = timezone(timedelta(hours=1))
        self.assertEqual(db.local_time("2026-06-30T23:45:12.000Z", lisbon_summer), "2026-07-01 00:45")

    def test_tracking_history_is_kept_and_not_duplicated(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 4000)
        db.mark_sold(1, 3000, 0)
        first = [
            {"event_id": "a", "occurred_at": "2026-10-01 09:00", "status": "Accepted",
             "location": "Lisboa", "milestone": "info_received"},
        ]
        db.record_tracking(1, "label_created", "2026-10-01 09:00 Accepted", first)
        later = first + [
            {"event_id": "b", "occurred_at": "2026-10-02 09:00", "status": "Departed",
             "location": None, "milestone": "in_transit"},
        ]
        db.record_tracking(1, "shipped", "2026-10-02 09:00 Departed", later)

        history = db.shipment_events(1)
        self.assertEqual([e["status"] for e in history], ["Departed", "Accepted"])
        shipment = db.shipments()[0]
        self.assertEqual((shipment["status"], shipment["last_event"]), ("shipped", "2026-10-02 09:00 Departed"))

    def test_a_stale_tracking_answer_does_not_undo_a_delivery(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 4000)
        db.mark_sold(1, 3000, 0)
        db.update_shipment(1, "delivered", "CTT", "AB1")  # set by hand
        db.record_tracking(1, "shipped", "2026-10-02 09:00 Departed", [])
        self.assertEqual(db.shipments()[0]["status"], "delivered")
        db.record_tracking(1, "returned", "2026-10-09 09:00 Returned", [])  # a real return still counts
        self.assertEqual(db.shipments()[0]["status"], "returned")

    def test_a_check_that_started_before_a_return_does_not_undo_it(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 4000)
        db.mark_sold(1, 3000, 0)
        db.update_shipment(1, "returned", "CTT", "AB1")  # set by hand while the check was running
        db.record_tracking(1, "delivered", "2026-10-02 09:00 Delivered", [], "AB1")
        self.assertEqual(db.shipments()[0]["status"], "returned")

    def test_an_answer_for_an_old_tracking_number_is_dropped(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 4000)
        db.mark_sold(1, 3000, 0)
        db.update_shipment(1, "shipped", "CTT", "OLD1")
        db.update_shipment(1, "shipped", "CTT", "NEW2")  # edited in another window mid-check
        old_event = [{"event_id": "a", "occurred_at": "2026-10-01 09:00", "status": "Delivered",
                      "location": None, "milestone": "delivered"}]
        saved = db.record_tracking(1, "delivered", "2026-10-01 09:00 Delivered", old_event, "OLD1")
        self.assertFalse(saved)
        self.assertEqual(db.shipment_events(1), [])
        self.assertEqual(db.shipments()[0]["status"], "shipped")
        self.assertTrue(db.record_tracking(1, "delivered", "2026-10-01 09:00 Delivered", old_event, "NEW2"))

    def test_new_tracking_number_drops_the_old_parcels_history(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 4000)
        db.mark_sold(1, 3000, 0)
        db.update_shipment(1, "shipped", "CTT", "WRONG1")
        db.record_tracking(1, "delivered", "2026-10-01 09:00 Delivered", [
            {"event_id": "a", "occurred_at": "2026-10-01 09:00", "status": "Delivered",
             "location": "Porto", "milestone": "delivered"},
        ])
        db.update_shipment(1, "delivered", "CTT", "WRONG1")  # same number keeps it
        self.assertEqual(len(db.shipment_events(1)), 1)
        db.update_shipment(1, "shipped", "CTT", "RIGHT2")
        self.assertEqual(db.shipment_events(1), [])
        self.assertIsNone(db.shipments()[0]["last_event"])

    def test_selling_twice_from_a_stale_window_keeps_the_first_sale(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 4000)
        db.mark_sold(1, 3000, 0)
        db.mark_sold(1, 2000, 500)
        self.assertEqual(db.query("SELECT sale_cents FROM listings")[0]["sale_cents"], 3000)
        self.assertEqual([s["shipping_cents"] for s in db.shipments()], [0])

    def test_editing_from_a_stale_window_leaves_a_sold_listing_alone(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 4000)
        db.mark_sold(1, 3000, 0)
        db.update_listing(1, "Jeans", "", "", "eBay", 2500, 4000)
        listing = db.query("SELECT platform, cost_cents FROM listings")[0]
        self.assertEqual((listing["platform"], listing["cost_cents"]), ("Depop", 1000))

    def test_selling_a_removed_listing_does_nothing(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 4000)
        db.delete_listing(1)
        db.mark_sold(1, 3000, 0)
        self.assertEqual(db.shipments(), [])

    def test_changing_a_fee_does_not_rewrite_past_sales(self):
        db.init()
        db.add_listing("Jeans", "", "", "eBay", 1000, 4000)
        db.mark_sold(1, 2000, 0)
        db.execute("UPDATE platforms SET fee_bps = 0, fee_fixed_cents = 0 WHERE name = 'eBay'")
        self.assertEqual(db.sold_listings()[0]["sale_fee_cents"], 286)

    def test_sales_from_before_the_fee_was_kept_get_filled_in(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 4000)
        db.mark_sold(1, 3000, 0)
        db.execute("ALTER TABLE listings DROP COLUMN sale_fee_cents")
        db.init()
        self.assertEqual(db.sold_listings()[0]["sale_fee_cents"], 300)
        self.assertEqual(db.query("SELECT sale_fee_cents FROM listings")[0]["sale_fee_cents"], 300)


if __name__ == "__main__":
    unittest.main()
