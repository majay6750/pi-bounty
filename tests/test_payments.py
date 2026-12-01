import os
import tempfile
import unittest
from pathlib import Path

import server


def payment(**overrides):
    record = {
        "identifier": "pay-1",
        "user_uid": "user-1",
        "amount": 1,
        "memo": server.PRODUCT_MEMO,
        "metadata": {"product": server.PRODUCT_ID},
        "direction": "user_to_app",
        "status": {
            "developer_approved": False,
            "developer_completed": False,
            "cancelled": False,
            "user_cancelled": False,
        },
    }
    record.update(overrides)
    return record


class ValidatePaymentTests(unittest.TestCase):
    def test_accepts_demo_purchase(self):
        self.assertIsNone(server.validate_payment(payment(), "user-1"))

    def test_rejects_wrong_amount(self):
        self.assertIn("amount", server.validate_payment(payment(amount=5), "user-1"))

    def test_rejects_other_pioneer(self):
        self.assertIn("different Pioneer", server.validate_payment(payment(), "user-2"))

    def test_rejects_other_product(self):
        self.assertIn("demo purchase", server.validate_payment(payment(metadata={"product": "other"})))

    def test_rejects_cancelled_payment(self):
        self.assertIn(
            "cancelled",
            server.validate_payment(payment(status={"cancelled": True})),
        )


class FulfillmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original = server.STORE_PATH
        server.STORE_PATH = Path(self.temp.name) / "payments.json"

    def tearDown(self):
        server.STORE_PATH = self.original
        self.temp.cleanup()

    def test_records_purchase_once(self):
        first = server.remember_payment(payment(), txid="tx-1", fulfilled=True)
        second = server.remember_payment(payment(), txid="tx-2", fulfilled=True)
        self.assertTrue(first["fulfilled"])
        self.assertEqual(second["txid"], "tx-1")
        self.assertEqual(server.stored_payment("pay-1")["txid"], "tx-1")

    def test_complete_rejects_a_second_transaction(self):
        os.environ["PI_NETWORK_API_KEY"] = "test-key"
        server.remember_payment(payment(), txid="tx-1", fulfilled=True)
        status, payload = server.complete_payment("pay-1", "tx-2", "user-1")
        self.assertEqual(status, 409)
        self.assertIn("different transaction", payload["error"])

    def test_approve_requires_server_key(self):
        os.environ.pop("PI_NETWORK_API_KEY", None)
        status, payload = server.approve_payment("pay-1", "user-1")
        self.assertEqual(status, 503)
        self.assertIn("PI_NETWORK_API_KEY", payload["error"])


if __name__ == "__main__":
    unittest.main()
