import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

import db
from finance import lowest_sale

APP = str(Path(db.__file__).with_name("app.py"))


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        patcher = patch.object(db, "DB_PATH", Path(self.folder.name) / "tracker.db")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.folder.cleanup)
        st.cache_resource.clear()

    def test_database_setup_runs_once_not_on_every_click(self):
        with patch.object(db, "init", wraps=db.init) as init:
            app = AppTest.from_file(APP, default_timeout=30).run()
            app.run()
        self.assertEqual(app.exception, [])
        self.assertEqual(init.call_count, 1)

    def test_fee_percent_cannot_go_over_100(self):
        with patch.object(st, "data_editor", wraps=st.data_editor) as editor:
            AppTest.from_file(APP, default_timeout=30).run()
        column = editor.call_args.kwargs["column_config"]["fee_pct"]
        self.assertEqual(column["type_config"]["max_value"], 100.0)

    def test_offer_starts_at_the_new_price_after_an_edit(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 2000)
        app = AppTest.from_file(APP, default_timeout=30).run()
        app.number_input(key="edit_1_price").set_value(30.0)
        next(b for b in app.button if b.label == "Save changes").click().run()
        self.assertEqual(app.exception, [])
        offer = next(n for n in app.number_input if n.label == "Buyer's offer (€)")
        self.assertEqual(offer.value, 30.0)

    def test_sales_can_be_downloaded_as_csv(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 2000)
        db.mark_sold(1, 2000, 300)
        app = AppTest.from_file(APP, default_timeout=30).run()
        self.assertEqual(app.exception, [])
        self.assertEqual(
            [b.proto.label for b in app.get("download_button")], ["Download sales as CSV", "Back up my data"]
        )

    def test_lowest_offer_follows_the_profit_asked_for(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 5000)
        fee = db.query("SELECT fee_bps, fee_fixed_cents FROM platforms WHERE name = 'Depop'")[0]
        app = AppTest.from_file(APP, default_timeout=30).run()
        self.assertEqual(app.exception, [])
        app.number_input(key="keep_1").set_value(20.0).run()
        self.assertEqual(app.exception, [])
        sale = lowest_sale(1000, fee["fee_bps"], fee["fee_fixed_cents"], 0, 2000)
        self.assertIn(f"Accept offers of €{sale // 100}.{sale % 100:02d} or more.", [s.value for s in app.success])

    def test_remove_listing_needs_the_confirm_box_ticked(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 2000)
        app = AppTest.from_file(APP, default_timeout=30).run()
        next(b for b in app.button if b.label == "Remove listing").click().run()
        self.assertEqual(app.exception, [])
        self.assertEqual(len(db.active_listings()), 1)
        self.assertTrue(any("Tick the box" in w.value for w in app.warning))
        app.checkbox(key="sure_1").check()
        next(b for b in app.button if b.label == "Remove listing").click().run()
        self.assertEqual(db.active_listings(), [])

    def test_parcel_heading_escapes_markdown_in_the_title(self):
        db.init()
        db.add_listing("Tee *new* $5 or $6 :red[L]", "", "", "Depop", 100, 500)
        db.mark_sold(1, 500, 0)
        app = AppTest.from_file(APP, default_timeout=30).run()
        self.assertEqual(app.exception, [])
        self.assertIn(r"Tee \*new\* \$5 or \$6 \:red\[L\]", [h.value for h in app.subheader])

    def test_ebay_dates_are_not_shown_as_raw_utc(self):
        db.init()
        db.save_settings({"ebay_client_id": "id", "ebay_client_secret": "secret", "ebay_refresh_token": "token"})
        stamp = "2026-11-10T23:45:12.000Z"
        app = AppTest.from_file(APP, default_timeout=30)
        app.session_state["ebay"] = {"Best offers": [{"item_id": "1", "expires": stamp}],
                                     "Orders": [{"order_id": "2", "date": stamp}, {"order_id": "3", "date": None}]}
        app.run()
        self.assertEqual(app.exception, [])
        offers, orders = app.dataframe[-2:]
        self.assertEqual(offers.value["expires"][0], db.local_time(stamp))
        self.assertEqual(orders.value["date"][0], db.local_time(stamp))


    def test_headline_sums_kept_profit_and_leaves_out_returns(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 2500)
        db.mark_sold(1, 2000, 350)  # 2000 - 200 fee - 1000 paid - 350 shipping
        db.add_listing("Coat", "", "", "eBay", 1500, 3000)
        db.mark_sold(2, 1000, 400)
        db.update_shipment(2, "returned", "", "")
        db.add_listing("Tee", "", "", "Vinted", 200, 800)
        app = AppTest.from_file(APP, default_timeout=30).run()
        # the return costs its €4.00 shipping, no fee and no cost price
        self.assertEqual(app.title[0].value, "1 listing live, 1 to pack, €0.50 made.")

    def test_relist_puts_a_returned_item_back_and_keeps_the_shipping_loss(self):
        db.init()
        db.add_listing("Coat", "", "", "Vinted", 1500, 3000)
        db.mark_sold(1, 2500, 400)
        db.update_shipment(1, "returned", "", "")
        app = AppTest.from_file(APP, default_timeout=30).run()
        self.assertEqual(app.title[0].value, "−€4.00 made.")
        next(b for b in app.button if b.label == "Relist").click().run()
        self.assertEqual(app.exception, [])
        self.assertEqual([l["title"] for l in db.active_listings()], ["Coat"])
        self.assertEqual(app.title[0].value, "1 listing live, −€4.00 made.")
        self.assertFalse(any(b.label == "Relist" for b in app.button))

    def test_headline_shows_a_loss_and_big_amounts(self):
        db.init()
        db.add_listing("Coat", "", "", "eBay", 1500, 3000)
        db.mark_sold(1, 1000, 0)  # 1000 - 158 fee - 1500 paid
        db.update_shipment(1, "shipped", "", "")
        self.assertEqual(AppTest.from_file(APP, default_timeout=30).run().title[0].value,
                         "1 on the way, −€6.58 made.")
        db.add_listing("Bag", "", "", "Vinted", 0, 150000)
        db.mark_sold(2, 123456, 0)
        self.assertEqual(AppTest.from_file(APP, default_timeout=30).run().title[0].value,
                         "1 to pack, 1 on the way, €1,227.98 made.")

    def test_new_listing_keeps_what_was_typed_until_it_saves(self):
        with patch.object(st, "form", wraps=st.form) as form:
            app = AppTest.from_file(APP, default_timeout=30).run()
        add_form = next(c for c in form.call_args_list if c.args[0] == "add_listing")
        self.assertFalse(add_form.kwargs.get("clear_on_submit", False))
        app.text_input(key="new_brand").set_value("Levi's")
        app.number_input(key="new_price").set_value(25.0)
        next(b for b in app.button if b.label == "Add listing").click().run()
        self.assertEqual(len(app.error), 1)
        self.assertEqual(app.text_input(key="new_brand").value, "Levi's")
        app.text_input(key="new_title").set_value("Jeans")
        next(b for b in app.button if b.label == "Add listing").click().run()
        self.assertEqual(app.exception, [])
        self.assertEqual(db.active_listings()[0]["brand"], "Levi's")
        self.assertEqual(app.text_input(key="new_title").value, "")
        self.assertEqual(app.number_input(key="new_price").value, 0.0)

    def receipt_for(self, offer, cost=1000, list_cents=2000, platform="Depop", shipping=0.0):
        db.init()
        db.add_listing("Jeans", "", "", platform, cost, list_cents)
        app = AppTest.from_file(APP, default_timeout=30).run()
        app.number_input(key=f"offer_1_{list_cents}").set_value(offer)
        app.number_input(key="shipping_1").set_value(shipping)
        app.run()
        self.assertEqual(app.exception, [])
        return next(h.value for h in app.get("html") if "receipt-title" in h.value)

    def test_receipt_shows_a_loss(self):
        html = self.receipt_for(10.0, cost=1500, list_cents=3000, platform="eBay")
        self.assertIn('<span class="loss">−€6.58</span>', html)
        self.assertIn("-65.8% margin, €20.00 under asking", html)

    def test_receipt_over_asking_is_a_gain(self):
        html = self.receipt_for(25.0, shipping=2.0)  # 2500 - 250 fee - 1000 paid - 200 shipping
        self.assertIn('<span class="gain">€10.50</span>', html)
        self.assertIn("42.0% margin, €5.00 over asking", html)

    def test_receipt_zero_margin_is_not_a_loss(self):
        html = self.receipt_for(20.0, cost=1800)  # 2000 - 200 fee - 1800 paid
        self.assertIn('<span class="gain">€0.00</span>', html)
        self.assertIn("0.0% margin, at asking price", html)

    def test_journey_marks_steps_done_and_now(self):
        db.init()
        db.add_listing("Jeans", "", "", "Depop", 1000, 2000)
        db.mark_sold(1, 2000, 0)
        db.update_shipment(1, "shipped", "", "")
        html = next(h.value for h in AppTest.from_file(APP, default_timeout=30).run().get("html") if "journey" in h.value)
        self.assertEqual(
            html,
            '<ol class="journey"><li class="done">To pack</li><li class="done">Label ready</li>'
            '<li class="now" aria-current="step">On the way</li><li>Delivered</li></ol>',
        )


if __name__ == "__main__":
    unittest.main()
