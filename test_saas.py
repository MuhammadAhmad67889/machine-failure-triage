"""SaaS behaviour: tenancy, roles, API keys, limits, workflow."""

import io
import json
import os
import tempfile
import unittest

os.environ["TRIAGE_DB"] = os.path.join(
    tempfile.mkdtemp(prefix="triage-test-"), "test.db")

import store  # noqa: E402
import web  # noqa: E402


def call(method, path, body=b"", content_type="application/x-www-form-urlencoded",
         cookie="", headers=None):
    environ = {
        "REQUEST_METHOD": method, "PATH_INFO": path,
        "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": content_type,
        "wsgi.input": io.BytesIO(body), "HTTP_COOKIE": cookie,
        "REMOTE_ADDR": "127.0.0.1",
    }
    for key, value in (headers or {}).items():
        environ["HTTP_" + key.upper().replace("-", "_")] = value
    captured = {}

    def start_response(status, response_headers):
        captured["status"] = int(status.split()[0])
        captured["headers"] = dict(response_headers)

    text = b"".join(web.application(environ, start_response)).decode()
    return captured["status"], captured["headers"], text


def login(email, password=store.DEMO_PASSWORD):
    status, headers, _ = call(
        "POST", "/login", f"email={email}&password={password}".encode())
    assert status == 303, status
    return headers["Set-Cookie"].split(";")[0]


def csrf_of(cookie):
    conn = store.connect()
    token = cookie.split("=", 1)[1]
    user = store.read_session_token(conn, token)
    conn.close()
    return user["csrf"]


class SaasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        call("GET", "/")  # seeds the demo workspace
        cls.admin = login("admin@demo.local")
        cls.operator = login("operator@demo.local")
        cls.viewer = login("viewer@demo.local")

    def test_public_pages_and_demo(self):
        for path in ("/", "/pricing", "/evaluation", "/login", "/signup"):
            status, _, text = call("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn("Machine-Failure Triage", text)
        status, headers, _ = call("GET", "/demo")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/app")

    def test_head_matches_get_without_body(self):
        for path in ("/", "/pricing", "/evaluation", "/login",
                     "/signup", "/healthz"):
            get_status, get_headers, text = call("GET", path)
            head_status, head_headers, head_text = call("HEAD", path)
            self.assertEqual(head_status, get_status, path)
            self.assertEqual(head_status, 200, path)
            self.assertEqual(head_text, "", path)
            self.assertEqual(head_headers["Content-Length"],
                             str(len(text.encode())), path)
            self.assertEqual(head_headers["Content-Type"],
                             get_headers["Content-Type"], path)
        # /demo signs you in, so HEAD must not trigger it.
        status, headers, text = call("HEAD", "/demo")
        self.assertEqual(status, 404)
        self.assertEqual(text, "")
        self.assertNotIn("Set-Cookie", headers)

    def test_dashboard_requires_login(self):
        status, headers, _ = call("GET", "/app")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/login")
        status, _, text = call("GET", "/app", cookie=self.admin)
        self.assertEqual(status, 200)
        self.assertIn("Demo Plant", text)
        self.assertIn("Riskiest runs", text)

    def test_wrong_password_rejected(self):
        status, _, text = call(
            "POST", "/login", b"email=admin@demo.local&password=wrong")
        self.assertEqual(status, 401)
        self.assertIn("wrong", text)

    def test_viewer_is_read_only(self):
        status, _, text = call(
            "POST", "/app/machines",
            f"csrf={csrf_of(self.viewer)}&name=Nope".encode(),
            cookie=self.viewer)
        self.assertEqual(status, 403)
        self.assertIn("read-only", text)

    def test_csrf_required(self):
        status, _, _ = call("POST", "/app/machines", b"name=Nope",
                            cookie=self.admin)
        self.assertEqual(status, 403)

    def test_tenant_isolation(self):
        # A second workspace must not see or touch demo data.
        status, headers, _ = call(
            "POST", "/signup",
            b"workspace=Other+Plant&email=owner@other.local"
            b"&password=longenough1")
        self.assertEqual(status, 303)
        other = headers["Set-Cookie"].split(";")[0]
        status, _, text = call("GET", "/app/queue", cookie=other)
        self.assertEqual(status, 200)
        self.assertIn("No runs yet", text)
        # Demo run id 1 belongs to another workspace: creating an
        # order for it from here must be refused, not leak.
        status, _, _ = call(
            "POST", "/app/work-orders",
            f"csrf={csrf_of(other)}&run_id=1".encode(), cookie=other)
        self.assertEqual(status, 403)

    def test_import_queue_and_work_order_flow(self):
        conn = store.connect()
        machine_id = store.list_machines(conn, 1)[0]["id"]
        conn.close()
        csv_text = ("type,air,process,rpm,torque,wear,TWF\n"
                    "L,300,307,1200,65,220,1\nM,298,310,1500,40,100,0")
        from urllib.parse import quote_plus
        body = (f"csrf={csrf_of(self.operator)}&machine_id={machine_id}"
                f"&csv={quote_plus(csv_text)}").encode()
        status, headers, _ = call("POST", "/app/import", body,
                                  cookie=self.operator)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/app/queue")
        status, _, text = call("GET", "/app/queue", cookie=self.operator)
        self.assertIn("Inspect first", text)

    def test_api_key_scopes_and_scores(self):
        status, _, _ = call("GET", "/api/v1/queue")
        self.assertEqual(status, 401)
        status, _, text = call(
            "POST", "/api/v1/score",
            json.dumps({"type": "L", "air": 300, "process": 307,
                        "rpm": 1200, "torque": 65, "wear": 220}).encode(),
            content_type="application/json",
            headers={"X-API-Key": store.DEMO_API_KEY})
        self.assertEqual(status, 200)
        result = json.loads(text)["results"][0]
        self.assertEqual(result["band"], "Inspect first")
        self.assertGreater(result["score"], 0.8)

    def test_api_rejects_bad_run(self):
        status, _, _ = call(
            "POST", "/api/v1/score",
            json.dumps({"type": "X", "air": 1}).encode(),
            content_type="application/json",
            headers={"X-API-Key": store.DEMO_API_KEY})
        self.assertEqual(status, 400)

    def test_plan_machine_limit_enforced(self):
        conn = store.connect()
        user_id = store.create_workspace(
            conn, "Tiny Plant", "tiny@plant.local", "longenough1")
        workspace_id = conn.execute(
            "SELECT workspace_id FROM users WHERE id = ?",
            (user_id,)).fetchone()["workspace_id"]
        for i in range(3):
            store.add_machine(conn, workspace_id, f"M{i}", "", "test")
        with self.assertRaises(ValueError):
            store.add_machine(conn, workspace_id, "M4", "", "test")
        conn.close()

    def test_passwords_are_hashed(self):
        conn = store.connect()
        user = store.find_user(conn, "admin@demo.local")
        self.assertNotIn(store.DEMO_PASSWORD, user["password_hash"])
        self.assertTrue(store.check_password(
            store.DEMO_PASSWORD, user["password_hash"]))
        conn.close()

    def test_production_without_secret_fails_closed(self):
        conn = store.connect()
        user = store.find_user(conn, "admin@demo.local")
        token, _ = store.make_session_token(user["id"])
        old = {k: os.environ.get(k)
               for k in ("VERCEL_ENV", "SESSION_SECRET")}
        try:
            os.environ["VERCEL_ENV"] = "production"
            os.environ.pop("SESSION_SECRET", None)
            # A token signed with the old public default is rejected,
            # and no new session can be issued.
            self.assertIsNone(store.read_session_token(conn, token))
            with self.assertRaises(RuntimeError):
                store.make_session_token(user["id"])
            os.environ["SESSION_SECRET"] = "x" * 64
            real_token, _ = store.make_session_token(user["id"])
            self.assertIsNotNone(
                store.read_session_token(conn, real_token))
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            conn.close()

    def test_old_public_scorer_still_works(self):
        status, _, text = call(
            "POST", "/score",
            b"type=L&air=300&process=307&rpm=1200&torque=65&wear=220")
        self.assertEqual(status, 200)
        self.assertIn("Inspect first", text)


if __name__ == "__main__":
    unittest.main()
