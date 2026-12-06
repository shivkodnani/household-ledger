import json
import tempfile
import threading
import unittest
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app


class NoActionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ledger-no-action-test-")
        self.old_db = app.DB
        app.DB = Path(self.temp.name) / "ledger.sqlite3"
        app.init_db(seed_merchants=False, bootstrap_admin=False)
        self.purchase_id = str(uuid.uuid4())
        self.payment_id = str(uuid.uuid4())
        with app.connect() as connection:
            for transaction_id, kind, amount in (
                (self.purchase_id, "Purchase", 4999.99),
                (self.payment_id, "Card payment", 5000.00),
            ):
                connection.execute(
                    "INSERT INTO transactions(id,date,description,amount_inr,kind,allocation,share_percent,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (transaction_id, "2026-11-01", kind, amount, kind, "Needs review", 0, "2026-11-01"),
                )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        app.DB = self.old_db
        self.temp.cleanup()

    def bulk(self, items):
        request = Request(
            f"http://127.0.0.1:{self.server.server_port}/api/transactions/bulk",
            data=json.dumps({"items": items}).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_no_action_clears_review_and_owes_zero_for_payment_and_purchase(self):
        status, result = self.bulk([
            {"id": self.purchase_id, "allocation": "No action"},
            {"id": self.payment_id, "allocation": "No action"},
        ])
        self.assertEqual(status, 200)
        self.assertEqual([item["owed_inr"] for item in result["items"]], [0, 0])
        with app.connect() as connection:
            rows = connection.execute("SELECT kind,allocation,share_percent FROM transactions ORDER BY amount_inr").fetchall()
        self.assertEqual([tuple(row) for row in rows], [
            ("Purchase", "No action", 0),
            ("Card payment", "No action", 0),
        ])
        status, _ = self.bulk([{"id": self.payment_id, "allocation": "Shared"}])
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
