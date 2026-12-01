"""Pi Hackathon server with Dev Bounty Board and Pi U2A payment verification."""

import json
import os
import threading
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
STORE_PATH = ROOT / "data" / "payments.json"
TASKS_PATH = ROOT / "data" / "tasks.json"
PORT = int(os.environ.get("PORT", "3000"))
PI_API = "https://api.minepi.com/v2"

PRODUCT_ID = "hackathon-demo"
PRODUCT_AMOUNT = 1
PRODUCT_MEMO = "Pi Hackathon demo purchase"

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self' https://sdk.minepi.com",
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self' https://socialchain.app https://api.minepi.com",
        "frame-ancestors 'self' https://*.pinet.com https://*.minepi.com",
        "base-uri 'self'",
        "form-action 'self'",
    ]
)

_store_lock = threading.Lock()
_tasks_lock = threading.Lock()


def load_env_file():
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def api_key():
    val = os.environ.get("PI_NETWORK_API_KEY", "").strip()
    if val:
        return val
    load_env_file()
    return os.environ.get("PI_NETWORK_API_KEY", "").strip()


def catalog():
    return {
        "product": PRODUCT_ID,
        "amount": PRODUCT_AMOUNT,
        "memo": PRODUCT_MEMO,
        "metadata": {"product": PRODUCT_ID},
    }


def read_json(handler):
    length = int(handler.headers.get("Content-Length", "0") or "0")
    raw = handler.rfile.read(length) if length else b"{}"
    return json.loads(raw.decode("utf-8"))


def bearer_token(handler):
    header = handler.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        token = header[7:].strip()
        return token or None
    return None


def platform_request(method, path, token, body=None, auth="bearer"):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(PI_API + path, data=data, method=method)
    if auth == "bearer":
        request.add_header("Authorization", f"Bearer {token}")
    else:
        request.add_header("Authorization", f"Key {token}")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read().decode("utf-8")
            return response.status, json.loads(payload) if payload else {}
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(detail) if detail else {}
        except json.JSONDecodeError:
            parsed = {"error": "Pi Platform API request failed"}
        return error.code, parsed


def unwrap_payment(payload):
    if isinstance(payload, dict) and isinstance(payload.get("payment"), dict):
        return payload["payment"]
    return payload if isinstance(payload, dict) else {}


def payment_status(payment):
    status = payment.get("status")
    return status if isinstance(status, dict) else {}


def validate_payment(payment, expected_uid=None):
    if not isinstance(payment, dict) or not payment.get("identifier"):
        return "Pi did not return a payment"
    if payment_status(payment).get("cancelled") or payment_status(payment).get("user_cancelled"):
        return "This payment is cancelled"
    direction = payment.get("direction")
    if direction is not None and direction != "user_to_app":
        return "Only user-to-app payments can be accepted"
    user_uid = payment.get("user_uid")
    if not user_uid:
        return "Payment is missing a Pi user"
    if expected_uid is not None and user_uid != expected_uid:
        return "This payment belongs to a different Pioneer"

    try:
        amount = float(payment.get("amount"))
    except (TypeError, ValueError):
        return "Invalid payment amount"

    metadata = payment.get("metadata") if isinstance(payment.get("metadata"), dict) else {}
    if metadata.get("type") == "dev_bounty":
        if amount <= 0 or amount > 10000:
            return "Bounty amount must be greater than 0"
        if not payment.get("memo"):
            return "Bounty payment memo is required"
        return None

    if amount != float(PRODUCT_AMOUNT):
        return "Payment amount does not match the demo purchase"
    if payment.get("memo") != PRODUCT_MEMO:
        return "Payment memo does not match the demo purchase"
    if metadata.get("product") != PRODUCT_ID:
        return "Payment is not for the demo purchase"
    return None


def load_store():
    if not STORE_PATH.exists():
        return {"payments": {}}
    return json.loads(STORE_PATH.read_text(encoding="utf-8-sig"))


def save_store(store):
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STORE_PATH.write_text(json.dumps(store, indent=2), encoding="utf-8")


def remember_payment(payment, txid=None, fulfilled=False):
    payment_id = payment["identifier"]
    metadata = payment.get("metadata") if isinstance(payment.get("metadata"), dict) else {}
    product_label = "dev_bounty" if metadata.get("type") == "dev_bounty" else PRODUCT_ID
    try:
        amt = float(payment.get("amount", PRODUCT_AMOUNT))
    except (TypeError, ValueError):
        amt = PRODUCT_AMOUNT
    with _store_lock:
        store = load_store()
        record = store["payments"].get(payment_id, {})
        if record.get("fulfilled"):
            return record
        record.update(
            {
                "paymentId": payment_id,
                "uid": payment.get("user_uid"),
                "product": product_label,
                "amount": amt,
                "fulfilled": bool(record.get("fulfilled") or fulfilled),
            }
        )
        if txid:
            record["txid"] = txid
        store["payments"][payment_id] = record
        save_store(store)
        return record


def stored_payment(payment_id):
    with _store_lock:
        return load_store()["payments"].get(payment_id)


def load_tasks_store():
    if not TASKS_PATH.exists():
        return {"tasks": []}
    data = json.loads(TASKS_PATH.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict) and isinstance(data.get("tasks"), list):
        return data
    return {"tasks": []}


def save_tasks_store(data):
    TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    TASKS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def verify_user(access_token):
    status, payload = platform_request("GET", "/me", access_token)
    print("PI /me status:", status, "payload:", payload)
    if status != 200:
        return status, None
    user = (
        payload.get("user")
        if isinstance(payload, dict) and isinstance(payload.get("user"), dict)
        else payload
    )
    if not isinstance(user, dict) or not user.get("uid"):
        return 502, None
    return 200, {"uid": user["uid"], "username": user.get("username") or "Pioneer"}


def load_payment(payment_id):
    status, payload = platform_request("GET", f"/payments/{payment_id}", api_key(), auth="key")
    if status != 200:
        return status, None
    payment = unwrap_payment(payload)
    if not payment.get("identifier"):
        payment = dict(payment)
        payment["identifier"] = payment_id
    return 200, payment


def missing_key_response():
    return 503, {
        "error": "Set PI_NETWORK_API_KEY on the server before this payment can continue"
    }


def approve_payment(payment_id, expected_uid=None):
    if not api_key():
        print("APPROVE ERROR: PI_NETWORK_API_KEY missing")
        return missing_key_response()
    load_status, load_payload = platform_request("GET", f"/payments/{payment_id}", api_key(), auth="key")
    print("GET /payment status:", load_status, "payload:", load_payload)
    if load_status != 200 or not isinstance(load_payload, dict):
        return 502, {"error": "Could not load this payment from Pi"}
    payment = unwrap_payment(load_payload)
    if not payment.get("identifier"):
        payment = dict(payment)
        payment["identifier"] = payment_id
    error = validate_payment(payment, expected_uid)
    if error:
        print("APPROVE VALIDATE ERROR:", error)
        return 422, {"error": error}
    remember_payment(payment)
    if payment_status(payment).get("developer_approved"):
        return 200, {"ok": True, "paymentId": payment_id, "alreadyApproved": True}
    approve_status, approve_payload = platform_request(
        "POST",
        f"/payments/{payment_id}/approve",
        api_key(),
        auth="key",
    )
    print("POST /approve status:", approve_status, "payload:", approve_payload)
    if approve_status not in (200, 201):
        return 502, {"error": "Pi did not approve this payment"}
    return 200, {"ok": True, "paymentId": payment_id}


def complete_payment(payment_id, txid, expected_uid=None):
    if not isinstance(txid, str) or not txid.strip():
        return 400, {"error": "txid is required"}
    txid = txid.strip()
    if not api_key():
        return missing_key_response()

    existing = stored_payment(payment_id)
    if existing and existing.get("fulfilled"):
        if existing.get("txid") and existing["txid"] != txid:
            return 409, {"error": "This payment was already completed with a different transaction"}
        return 200, {
            "ok": True,
            "paymentId": payment_id,
            "message": "Bounty / demo purchase already recorded",
        }

    status, payment = load_payment(payment_id)
    if status != 200 or payment is None:
        return 502, {"error": "Could not load this payment from Pi"}
    error = validate_payment(payment, expected_uid)
    if error:
        return 422, {"error": error}
    if not payment_status(payment).get("developer_approved"):
        return 409, {"error": "Payment is not approved yet"}

    transaction = payment.get("transaction") if isinstance(payment.get("transaction"), dict) else {}
    recorded_txid = transaction.get("txid")
    if recorded_txid and recorded_txid != txid:
        return 422, {"error": "Transaction id does not match this payment"}

    if existing and existing.get("txid") and existing["txid"] != txid:
        return 409, {"error": "This payment was already completed with a different transaction"}

    if not payment_status(payment).get("developer_completed"):
        complete_status, _payload = platform_request(
            "POST",
            f"/payments/{payment_id}/complete",
            api_key(),
            {"txid": txid},
            auth="key",
        )
        if complete_status not in (200, 201):
            return 502, {"error": "Pi did not complete this payment"}

    record = remember_payment(payment, txid=txid, fulfilled=True)
    message = "Demo purchase recorded" if record.get("fulfilled") else "Demo purchase already recorded"
    return 200, {"ok": True, "paymentId": payment_id, "message": message}


def resolve_incomplete(payment_id):
    if not api_key():
        return missing_key_response()
    status, payment = load_payment(payment_id)
    if status != 200 or payment is None:
        return 502, {"error": "Could not load this payment from Pi"}
    error = validate_payment(payment)
    if error:
        return 422, {"error": error}

    flags = payment_status(payment)
    if not flags.get("developer_approved"):
        approve_status, body = approve_payment(payment_id)
        if approve_status != 200:
            return approve_status, body

    transaction = payment.get("transaction") if isinstance(payment.get("transaction"), dict) else {}
    txid = transaction.get("txid")
    if txid and not flags.get("developer_completed"):
        return complete_payment(payment_id, txid)

    if flags.get("developer_completed") or (stored_payment(payment_id) or {}).get("fulfilled"):
        return 200, {"ok": True, "paymentId": payment_id, "message": "Purchase already recorded"}
    return 200, {"ok": True, "paymentId": payment_id, "message": "Unfinished payment approved"}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PUBLIC), **kwargs)

    def end_headers(self):
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/health":
            self.send_json(200, {"ok": True})
            return
        if path == "/api/catalog":
            self.send_json(200, catalog())
            return
        if path == "/api/tasks":
            with _tasks_lock:
                data = load_tasks_store()
            self.send_json(200, {"tasks": data["tasks"]})
            return
        super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        routes = {
            "/api/session": self.handle_session,
            "/api/payments/approve": self.handle_approve,
            "/api/payments/complete": self.handle_complete,
            "/api/payments/incomplete": self.handle_incomplete,
            "/api/tasks": self.handle_create_task,
            "/api/tasks/claim": self.handle_claim_task,
            "/api/tasks/submit": self.handle_submit_task,
            "/api/tasks/release": self.handle_release_task,
        }
        handler = routes.get(path)
        if handler is None:
            self.send_json(404, {"error": "Not found"})
            return
        try:
            body = read_json(self)
        except json.JSONDecodeError:
            self.send_json(400, {"error": "Invalid JSON"})
            return
        handler(body)

    def current_user_info(self):
        token = bearer_token(self)
        if not token:
            self.send_json(401, {"error": "Sign in with Pi first"})
            return None
        status, user = verify_user(token)
        if status == 401 or user is None:
            self.send_json(401, {"error": "Pi rejected the access token"})
            return None
        if status != 200:
            self.send_json(502, {"error": "Pi Platform API did not verify this user"})
            return None
        return user

    def current_uid(self):
        user = self.current_user_info()
        return user["uid"] if user else None

    def handle_session(self, body):
        access_token = body.get("accessToken")
        if not isinstance(access_token, str) or not access_token:
            self.send_json(400, {"error": "accessToken is required"})
            return
        status, user = verify_user(access_token)
        if status == 401 or user is None and status == 401:
            self.send_json(401, {"error": "Pi rejected the access token"})
            return
        if status != 200 or user is None:
            self.send_json(502, {"error": "Pi Platform API did not verify this user"})
            return
        self.send_json(200, {"user": user})

    def handle_approve(self, body):
        uid = self.current_uid()
        if uid is None:
            return
        payment_id = body.get("paymentId")
        if not isinstance(payment_id, str) or not payment_id:
            self.send_json(400, {"error": "paymentId is required"})
            return
        status, payload = approve_payment(payment_id, uid)
        self.send_json(status, payload)

    def handle_complete(self, body):
        uid = self.current_uid()
        if uid is None:
            return
        payment_id = body.get("paymentId")
        if not isinstance(payment_id, str) or not payment_id:
            self.send_json(400, {"error": "paymentId is required"})
            return
        status, payload = complete_payment(payment_id, body.get("txid"), uid)
        self.send_json(status, payload)

    def handle_incomplete(self, body):
        payment = body.get("payment") if isinstance(body.get("payment"), dict) else {}
        payment_id = body.get("paymentId") or payment.get("identifier")
        if not isinstance(payment_id, str) or not payment_id:
            self.send_json(400, {"error": "paymentId is required"})
            return
        status, payload = resolve_incomplete(payment_id)
        self.send_json(status, payload)

    def handle_create_task(self, body):
        user = self.current_user_info()
        if user is None:
            return
        title = str(body.get("title") or "").strip()
        description = str(body.get("description") or "").strip()
        payment_id = str(body.get("paymentId") or "").strip()
        try:
            amount_pi = float(body.get("amount_pi", 1))
        except (TypeError, ValueError):
            amount_pi = 0

        if not title or len(title) < 3:
            self.send_json(400, {"error": "Task title is required (min 3 chars)"})
            return
        if not description:
            self.send_json(400, {"error": "Task description is required"})
            return
        if amount_pi <= 0 or amount_pi > 10000:
            self.send_json(400, {"error": "Bounty Pi amount must be positive"})
            return
        if not payment_id:
            self.send_json(400, {"error": "Pi bounty paymentId is required to post task"})
            return

        rec = stored_payment(payment_id)
        if not rec or not rec.get("fulfilled"):
            self.send_json(400, {"error": "Bounty Pi payment is not completed yet"})
            return

        now = datetime.now(timezone.utc).isoformat()
        task = {
            "id": f"bounty_{uuid.uuid4().hex[:8]}",
            "title": title,
            "description": description,
            "amount_pi": amount_pi,
            "payment_id": payment_id,
            "status": "open",
            "client_uid": user["uid"],
            "client_username": user["username"],
            "dev_uid": None,
            "dev_username": None,
            "submission_url": "",
            "submission_notes": "",
            "created_at": now,
            "updated_at": now,
        }
        with _tasks_lock:
            store = load_tasks_store()
            store["tasks"].insert(0, task)
            save_tasks_store(store)
        self.send_json(201, {"ok": True, "task": task})

    def handle_claim_task(self, body):
        user = self.current_user_info()
        if user is None:
            return
        task_id = str(body.get("taskId") or "").strip()
        if not task_id:
            self.send_json(400, {"error": "taskId is required"})
            return
        with _tasks_lock:
            store = load_tasks_store()
            for task in store["tasks"]:
                if task["id"] == task_id:
                    if task["status"] != "open":
                        self.send_json(409, {"error": f"Task is already {task['status']}"})
                        return
                    task["status"] = "claimed"
                    task["dev_uid"] = user["uid"]
                    task["dev_username"] = user["username"]
                    task["updated_at"] = datetime.now(timezone.utc).isoformat()
                    save_tasks_store(store)
                    self.send_json(200, {"ok": True, "task": task})
                    return
        self.send_json(404, {"error": "Task not found"})

    def handle_submit_task(self, body):
        user = self.current_user_info()
        if user is None:
            return
        task_id = str(body.get("taskId") or "").strip()
        submission_url = str(body.get("submissionUrl") or "").strip()
        submission_notes = str(body.get("submissionNotes") or "").strip()
        if not task_id:
            self.send_json(400, {"error": "taskId is required"})
            return
        if not submission_url and not submission_notes:
            self.send_json(400, {"error": "Provide a deliverable link or submission notes"})
            return
        with _tasks_lock:
            store = load_tasks_store()
            for task in store["tasks"]:
                if task["id"] == task_id:
                    if task["status"] not in ("claimed", "submitted"):
                        self.send_json(409, {"error": "Task cannot be submitted in its current state"})
                        return
                    if task.get("dev_uid") and task["dev_uid"] != user["uid"]:
                        self.send_json(403, {"error": "Only the assigned developer can submit this task"})
                        return
                    task["dev_uid"] = user["uid"]
                    task["dev_username"] = user["username"]
                    task["submission_url"] = submission_url
                    task["submission_notes"] = submission_notes
                    task["status"] = "submitted"
                    task["updated_at"] = datetime.now(timezone.utc).isoformat()
                    save_tasks_store(store)
                    self.send_json(200, {"ok": True, "task": task})
                    return
        self.send_json(404, {"error": "Task not found"})

    def handle_release_task(self, body):
        user = self.current_user_info()
        if user is None:
            return
        task_id = str(body.get("taskId") or "").strip()
        if not task_id:
            self.send_json(400, {"error": "taskId is required"})
            return
        with _tasks_lock:
            store = load_tasks_store()
            for task in store["tasks"]:
                if task["id"] == task_id:
                    if task["status"] != "submitted":
                        self.send_json(409, {"error": "Task must be submitted before releasing bounty"})
                        return
                    if task.get("client_uid") != user["uid"]:
                        self.send_json(403, {"error": "Only the task poster can approve and release bounty"})
                        return
                    task["status"] = "paid"
                    task["paid_at"] = datetime.now(timezone.utc).isoformat()
                    task["updated_at"] = task["paid_at"]
                    save_tasks_store(store)
                    self.send_json(200, {"ok": True, "task": task})
                    return
        self.send_json(404, {"error": "Task not found"})

    def send_json(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))


def main():
    load_env_file()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Pi Hackathon server listening on http://localhost:{PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()

