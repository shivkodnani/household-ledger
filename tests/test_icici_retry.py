import json
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app
from http.server import ThreadingHTTPServer


class IciciRetryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ledger-icici-retry-test-")
        self.old_db = app.DB
        app.DB = Path(self.temp.name) / "ledger.sqlite3"
        app.init_db(seed_merchants=False, bootstrap_admin=False)
        self.statement_id = str(uuid.uuid4())
        pdf = Path(self.temp.name) / "retained.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        with app.connect() as connection:
            connection.execute(
                "INSERT INTO statements(id,filename,bank,card_name,period,file_path,uploaded_at,extraction_status,transaction_count,statement_month) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.statement_id,"retained.pdf","ICICI","Amazon Pay","Nov 2026",str(pdf),"2026-12-04","error",0,"2026-11"),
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

    def request_retry(self):
        url = f"http://127.0.0.1:{self.server.server_port}/api/statements/{self.statement_id}/retry"
        request = Request(url, data=b"{}", method="POST", headers={"Content-Type":"application/json"})
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_retry_uses_retained_pdf_and_does_not_duplicate_lines(self):
        rows = [
            {"date":"2026-11-01","description":"Test purchase","amount_inr":99.99,"kind":"Purchase","person":"Me","allocation":"Needs review"},
            {"date":"2026-11-02","description":"Test payment","amount_inr":100.00,"kind":"Card payment","person":"Me","allocation":"Card payment"},
            {"date":"2026-11-03","description":"Second purchase","amount_inr":50.01,"kind":"Purchase","person":"Me","allocation":"Needs review"},
        ]
        with patch.object(app, "extract_icici_pdf", return_value=(rows, 1, {"statement_month":"2026-11","expected_charges_inr":150.00})) as extract:
            status, response = self.request_retry()
        self.assertEqual(status, 200)
        self.assertEqual(response["transaction_count"], 3)
        extract.assert_called_once()
        with app.connect() as connection:
            statement = connection.execute("SELECT extraction_status,extraction_error,transaction_count,extracted_charges_inr,reconciliation_status FROM statements WHERE id=?",(self.statement_id,)).fetchone()
            transactions = connection.execute("SELECT kind,amount_inr,allocation FROM transactions WHERE statement_id=? ORDER BY date",(self.statement_id,)).fetchall()
        self.assertEqual(tuple(statement), ("ready","",3,150.0,"matched"))
        self.assertEqual([(row["kind"],row["amount_inr"],row["allocation"]) for row in transactions],
                         [("Purchase",99.99,"Needs review"),("Card payment",100.0,"Card payment"),("Purchase",50.01,"Needs review")])
        status, _ = self.request_retry()
        self.assertEqual(status, 409)
        with app.connect() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM transactions WHERE statement_id=?",(self.statement_id,)).fetchone()[0],3)

    def test_retry_keeps_failure_available_for_diagnosis(self):
        with patch.object(app, "extract_icici_pdf", side_effect=RuntimeError("PDF unlock failed")):
            status, response = self.request_retry()
        self.assertEqual(status, 500)
        self.assertIn("PDF unlock failed", response["error"])
        with app.connect() as connection:
            statement = connection.execute("SELECT extraction_status,extraction_error,transaction_count FROM statements WHERE id=?",(self.statement_id,)).fetchone()
        self.assertEqual(tuple(statement), ("error","PDF unlock failed",0))

    def test_one_paisa_difference_needs_attention(self):
        rows = [{"date":"2026-11-01","description":"Test purchase","amount_inr":4999.99,"kind":"Purchase","person":"Me","allocation":"Needs review"}]
        with patch.object(app, "extract_icici_pdf", return_value=(rows, 1, {"statement_month":"2026-11","expected_charges_inr":5000.00})):
            status, response = self.request_retry()
        self.assertEqual(status, 200)
        self.assertEqual(response["reconciliation_status"], "needs attention")
        self.assertEqual(response["reconciliation_difference_inr"], -0.01)


if __name__ == "__main__":
    unittest.main()
