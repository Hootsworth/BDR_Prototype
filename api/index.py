"""Vercel adapter for the existing local HTTP API.

Vercel invokes Python functions from api/*.py. The local app's server.py is
still the source of truth; this adapter preserves the original route path
after vercel.json rewrites /api/* here.
"""
from http.server import BaseHTTPRequestHandler
import hashlib
import hmac
import os
from urllib.parse import parse_qs, urlsplit, urlencode

from firebase_backend import set_vercel_oidc_token
from server import ProxyHTTPRequestHandler


class handler(ProxyHTTPRequestHandler):
    def _is_trusted_bridge_request(self):
        if not os.environ.get("VERCEL") or urlsplit(self.path).path != "/_python":
            return True
        expected = str(os.environ.get("VERCEL_BACKEND_BRIDGE_SECRET") or "")
        if not expected:
            fallback = str(os.environ.get("CLERK_SECRET_KEY") or os.environ.get("TOKEN_ENCRYPTION_KEY") or os.environ.get("FIREBASE_PROJECT_ID") or "")
            if fallback:
                expected = hmac.new(b"connectem_bridge_salt", fallback.encode('utf-8'), hashlib.sha256).hexdigest()
        supplied = str(self.headers.get("x-connectem-bridge-secret") or "")
        return bool(expected and supplied and hmac.compare_digest(expected, supplied))

    def _restore_route(self):
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query, keep_blank_values=True)
        route = query.pop("route", [""])[0]
        if not route:
            route = parsed.path.removeprefix("/api/")
        original_query = urlencode(query, doseq=True)
        self.path = "/app-config.js" if route == "app-config.js" else "/api/" + route.lstrip("/")
        if original_query:
            self.path += "?" + original_query

    def do_GET(self):
        if not self._is_trusted_bridge_request():
            self.send_error(404)
            return
        set_vercel_oidc_token(self.headers.get("x-connectem-oidc-token"))
        try:
            self._restore_route()
            return ProxyHTTPRequestHandler.do_GET(self)
        except Exception as exc:
            from server import json_response
            json_response(self, 500, {'success': False, 'error': f'Backend error: {exc}'})
        finally:
            set_vercel_oidc_token("")

    def do_POST(self):
        if not self._is_trusted_bridge_request():
            self.send_error(404)
            return
        set_vercel_oidc_token(self.headers.get("x-connectem-oidc-token"))
        try:
            self._restore_route()
            return ProxyHTTPRequestHandler.do_POST(self)
        except Exception as exc:
            from server import json_response
            json_response(self, 500, {'success': False, 'error': f'Backend error: {exc}'})
        finally:
            set_vercel_oidc_token("")

    def do_PUT(self):
        if not self._is_trusted_bridge_request():
            self.send_error(404)
            return
        set_vercel_oidc_token(self.headers.get("x-connectem-oidc-token"))
        try:
            self._restore_route()
            return ProxyHTTPRequestHandler.do_PUT(self)
        except Exception as exc:
            from server import json_response
            json_response(self, 500, {'success': False, 'error': f'Backend error: {exc}'})
        finally:
            set_vercel_oidc_token("")

    def do_DELETE(self):
        if not self._is_trusted_bridge_request():
            self.send_error(404)
            return
        set_vercel_oidc_token(self.headers.get("x-connectem-oidc-token"))
        try:
            self._restore_route()
            return ProxyHTTPRequestHandler.do_DELETE(self)
        except Exception as exc:
            from server import json_response
            json_response(self, 500, {'success': False, 'error': f'Backend error: {exc}'})
        finally:
            set_vercel_oidc_token("")

    def do_OPTIONS(self):
        if not self._is_trusted_bridge_request():
            self.send_error(404)
            return
        set_vercel_oidc_token(self.headers.get("x-connectem-oidc-token"))
        try:
            self._restore_route()
            return ProxyHTTPRequestHandler.do_OPTIONS(self)
        except Exception as exc:
            from server import json_response
            json_response(self, 500, {'success': False, 'error': f'Backend error: {exc}'})
        finally:
            set_vercel_oidc_token("")
