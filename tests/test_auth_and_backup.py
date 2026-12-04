import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import api.index as vercel_api
import server


class AuthAndBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.paths = patch.multiple(
            server,
            DB_PATH=str(root / "app.sqlite3"),
            DATA_DIR=str(root),
            WORKBOOK_PATH=str(root / "state.xlsx"),
        )
        self.paths.start()

        state = server.default_workbook_state()
        state["contacts"] = [
            {
                "id": 100,
                "fullName": "Existing Influencer",
                "email": "existing@partner.test",
                "company": "Apex Advisory",
                "jobTitle": "Partner",
                "isInfluencer": True,
                "passwordHash": server.hash_portal_password("ExistingPass123!"),
                "referrals": [],
                "referralCredits": 120,
            },
            {
                "id": "partner_50",
                "fullName": "String ID Influencer",
                "email": "stringid@partner.test",
                "company": "String Co",
                "jobTitle": "Advisor",
                "isInfluencer": True,
                "referrals": [],
            },
            {
                "id": "non_numeric",
                "fullName": "Non Numeric Contact",
                "email": "nonnum@example.test",
                "isInfluencer": False,
            },
        ]
        server.write_workbook_state(state)

    def tearDown(self):
        self.paths.stop()
        self.temp_dir.cleanup()

    def do_request(self, method, path, data=None, headers=None, client_ip="127.0.0.1"):
        body = json.dumps(data).encode("utf-8") if data is not None else b""
        req_headers = {"Content-Length": str(len(body))}
        if data is not None:
            req_headers["Content-Type"] = "application/json"
        if headers:
            req_headers.update(headers)

        captured = {}

        class Harness(server.ProxyHTTPRequestHandler):
            def __init__(self):
                self.path = path
                self.rfile = io.BytesIO(body)
                self.wfile = io.BytesIO()
                self.headers = req_headers
                self.client_address = (client_ip, 12345)
                self.server = type("ServerStub", (), {"server_name": "localhost", "server_port": 8001})()

            def send_response(self, code, message=None):
                captured["status"] = code

            def send_header(self, keyword, value):
                captured.setdefault("headers", {})[keyword] = value

            def end_headers(self):
                pass

        harness = Harness()
        fn = getattr(harness, f"do_{method}")
        fn()
        raw = harness.wfile.getvalue().decode("utf-8")
        parsed = json.loads(raw) if raw else {}
        return captured.get("status"), captured.get("headers", {}), parsed

    def test_partner_signup_validation_dedupe_mixed_ids_and_login(self):
        # Missing / short password -> 400
        status, _, res = self.do_request("POST", "/api/go/onboard", {
            "fullName": "New Partner",
            "email": "new@partner.test",
            "company": "Test Co",
            "jobTitle": "Director",
            "password": "short",
        })
        self.assertEqual(status, 400)
        self.assertFalse(res.get("success"))

        # Invalid email -> 400
        status, _, res = self.do_request("POST", "/api/go/onboard", {
            "fullName": "New Partner",
            "email": "invalid-email",
            "password": "ValidPassword123!",
        })
        self.assertEqual(status, 400)

        # Duplicate influencer email -> 409
        status, _, res = self.do_request("POST", "/api/go/onboard", {
            "fullName": "Dup Partner",
            "email": "EXISTING@partner.test",
            "password": "ValidPassword123!",
        })
        self.assertEqual(status, 409)

        # Successful signup handles mixed string/int IDs and hashes password
        status, _, res = self.do_request("POST", "/api/go/onboard", {
            "fullName": "Alex Rivera",
            "email": "alex@rivera.io",
            "company": "Rivera Ventures",
            "jobTitle": "Managing Partner",
            "password": "StrongPassword99!",
        })
        self.assertEqual(status, 201)
        self.assertTrue(res.get("success"))
        self.assertTrue(res.get("token"))
        self.assertEqual(res["partner"]["id"], "partner_101")
        self.assertNotIn("passwordHash", res["partner"])

        # Immediate login with the newly created password succeeds
        login_status, _, login_res = self.do_request("POST", "/api/go/login", {
            "email": "alex@rivera.io",
            "password": "StrongPassword99!",
        })
        self.assertEqual(login_status, 200)
        self.assertTrue(login_res.get("success"))
        self.assertEqual(login_res["partner"]["email"], "alex@rivera.io")

    def test_partner_login_rejects_unknown_empty_wrong_and_passwordless(self):
        # Empty password -> 400
        status, _, res = self.do_request("POST", "/api/go/login", {
            "email": "existing@partner.test",
            "password": "",
        })
        self.assertEqual(status, 400)
        self.assertFalse(res.get("success"))

        # Unknown email -> 401 (never falls back to first influencer)
        status, _, res = self.do_request("POST", "/api/go/login", {
            "email": "nobody@unknown.test",
            "password": "SomePassword123!",
        })
        self.assertEqual(status, 401)
        self.assertIn("No influencer account found", res.get("error", ""))

        # Wrong password -> 401
        status, _, res = self.do_request("POST", "/api/go/login", {
            "email": "existing@partner.test",
            "password": "WrongPassword!",
        })
        self.assertEqual(status, 401)

        # Passwordless account -> 401
        status, _, res = self.do_request("POST", "/api/go/login", {
            "email": "stringid@partner.test",
            "password": "AnyPassword123!",
        })
        self.assertEqual(status, 401)

    def test_go_session_requires_valid_token_without_fallback(self):
        # Missing token -> 401
        status, _, _ = self.do_request("GET", "/api/go/session")
        self.assertEqual(status, 401)

        # Invalid token -> 401
        status, _, _ = self.do_request("GET", "/api/go/session", headers={"Authorization": "Bearer invalid_tok_999"})
        self.assertEqual(status, 401)

        # Valid token after login -> 200
        _, _, login_res = self.do_request("POST", "/api/go/login", {
            "email": "existing@partner.test",
            "password": "ExistingPass123!",
        })
        token = login_res["token"]
        status, _, sess_res = self.do_request("GET", "/api/go/session", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(status, 200)
        self.assertEqual(sess_res["data"]["email"], "existing@partner.test")

    def test_go_change_password_validates_email_and_current_password(self):
        # Unknown email -> 404 (never falls back to first influencer)
        status, _, _ = self.do_request("POST", "/api/go/change-password", {
            "email": "unknown@partner.test",
            "currentPassword": "ExistingPass123!",
            "newPassword": "NewPassword123!",
        })
        self.assertEqual(status, 404)

        # Missing currentPassword -> 400
        status, _, _ = self.do_request("POST", "/api/go/change-password", {
            "email": "existing@partner.test",
            "newPassword": "NewPassword123!",
        })
        self.assertEqual(status, 400)

        # Wrong currentPassword -> 400
        status, _, _ = self.do_request("POST", "/api/go/change-password", {
            "email": "existing@partner.test",
            "currentPassword": "WrongCurrentPassword!",
            "newPassword": "NewPassword123!",
        })
        self.assertEqual(status, 400)

        # Matching currentPassword -> 200 and new password works
        status, _, res = self.do_request("POST", "/api/go/change-password", {
            "email": "existing@partner.test",
            "currentPassword": "ExistingPass123!",
            "newPassword": "UpdatedPassword456!",
        })
        self.assertEqual(status, 200)
        self.assertTrue(res.get("success"))

        login_status, _, _ = self.do_request("POST", "/api/go/login", {
            "email": "existing@partner.test",
            "password": "UpdatedPassword456!",
        })
        self.assertEqual(login_status, 200)

    def test_admin_backup_and_sync_enforce_auth_and_strip_secrets(self):
        with patch.dict(os.environ, {"HOSTED_API_ONLY": "true"}):
            # Unauthenticated requests fail with 401
            status, _, _ = self.do_request("GET", "/api/admin/backup", client_ip="203.0.113.10")
            self.assertEqual(status, 401)
            status, _, _ = self.do_request("POST", "/api/admin/backup/sync", {}, client_ip="203.0.113.10")
            self.assertEqual(status, 401)

            admin_token = server.generate_admin_token(email="murali@connectem.ai", role="admin")
            auth_headers = {"Authorization": f"Bearer {admin_token}"}

            status, _, backup_res = self.do_request("GET", "/api/admin/backup", headers=auth_headers, client_ip="203.0.113.10")
            self.assertEqual(status, 200)
            self.assertTrue(backup_res.get("success"))
            self.assertEqual(backup_res["summary"]["totalContacts"], 3)
            self.assertEqual(backup_res["summary"]["totalInfluencers"], 2)
            for c in backup_res["state"]["contacts"]:
                self.assertNotIn("passwordHash", c)
                self.assertNotIn("temporaryPassword", c)

            status, _, sync_res = self.do_request("POST", "/api/admin/backup/sync", {}, headers=auth_headers, client_ip="203.0.113.10")
            self.assertEqual(status, 200)
            self.assertTrue(sync_res.get("success"))
            self.assertEqual(sync_res.get("status"), "saved")

    def test_vercel_api_handler_supports_put_delete_options(self):
        for method_name in ("do_GET", "do_POST", "do_PUT", "do_DELETE", "do_OPTIONS"):
            self.assertTrue(callable(getattr(vercel_api.handler, method_name, None)), f"Missing {method_name} on Vercel handler")

    def test_vercel_json_rewrites_signup_and_login(self):
        vercel_path = Path(__file__).resolve().parents[1] / "vercel.json"
        config = json.loads(vercel_path.read_text(encoding="utf-8"))
        rewrite_sources = {r["source"]: r["destination"] for r in config.get("rewrites", [])}
        self.assertEqual(rewrite_sources.get("/signup"), "/partner-portal.html")
        self.assertEqual(rewrite_sources.get("/login"), "/partner-portal.html")
        self.assertEqual(rewrite_sources.get("/partner-portal/signup"), "/partner-portal.html")
        self.assertEqual(rewrite_sources.get("/partner-portal/login"), "/partner-portal.html")

    def test_google_oauth_callback_admin_rejection_and_partner_login_signup(self):
        with patch.dict(os.environ, {
            "TOKEN_ENCRYPTION_KEY": "mock-test-key-for-oauth-state-signing",
            "GOOGLE_CLIENT_ID": "mock-client-id",
            "GOOGLE_CLIENT_SECRET": "mock-client-secret",
        }):
            # 1. Unauthorized Google email on Admin OAuth redirects with auth_error=unauthorized_google
            admin_state = server.create_google_oauth_state(return_url="https://admin.connectem.ai/")
            with patch("server.post_form", return_value=(200, {"access_token": "tok_admin_bad", "expires_in": 3600})), \
                 patch("server.google_api", return_value=(200, {"email": "intruder@gmail.com", "name": "Intruder"})):
                status, headers, _ = self.do_request("GET", f"/api/google/oauth/callback?code=abc&state={admin_state}")
            self.assertEqual(status, 302)
            self.assertIn("auth_error=unauthorized_google", headers.get("Location", ""))
            self.assertNotIn("token=", headers.get("Location", ""))

            # 2. Partner Auth OAuth creates/logs in influencer and redirects with go_token
            partner_state = server.create_google_oauth_state(
                return_url="https://go.connectem.ai/partner-portal",
                partner_auth="signup",
            )
            with patch("server.post_form", return_value=(200, {"access_token": "tok_partner_ok", "expires_in": 3600})), \
                 patch("server.google_api", return_value=(200, {"email": "newgoogle@partner.test", "name": "Google Partner"})):
                status, headers, _ = self.do_request("GET", f"/api/google/oauth/callback?code=xyz&state={partner_state}")
            self.assertEqual(status, 302)
            loc = headers.get("Location", "")
            self.assertIn("go_token=token_partner_", loc)
            self.assertIn("go_email=newgoogle%40partner.test", loc)
            self.assertIn("is_new=1", loc)
            self.assertIn("gtm_partner_google_session=", headers.get("Set-Cookie", ""))


if __name__ == "__main__":
    unittest.main()
