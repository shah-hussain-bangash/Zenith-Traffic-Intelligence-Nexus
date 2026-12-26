"""Offline checks for the local Google OAuth setup helper."""
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from tools.connect_google import SCOPES, REDIRECT, credential_values, exchange_code, make_authorization, update_env

class GoogleSetupTests(unittest.TestCase):
    def test_authorization_url_is_scoped_and_state_bound(self):
        url = urlsplit(make_authorization("test.apps.googleusercontent.com", "state-test", "verifier-test"))
        q = parse_qs(url.query)
        self.assertEqual(url.netloc, "accounts.google.com")
        self.assertEqual(q["redirect_uri"], [REDIRECT])
        self.assertEqual(set(q["scope"][0].split()), set(SCOPES))
        self.assertEqual(q["state"], ["state-test"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertNotIn("verifier-test", url.query)

    def test_preserves_unrelated_env_and_replaces_target_only(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env.local"
            p.write_text("ZTIN_SYNC_WORKER=0\n# keep\nZTIN_SITE_7_GA4_CLIENT_ID=old\nZTIN_SITE_9_GA4_CLIENT_ID=other\n", encoding="utf-8")
            values = credential_values("7", "client.apps.googleusercontent.com", "fake-secret", "fake/refresh")
            update_env(p, values)
            update_env(p, values)
            content = p.read_text(encoding="utf-8")
            self.assertIn("ZTIN_SITE_9_GA4_CLIENT_ID=other", content)
            self.assertIn("# keep", content)
            self.assertEqual(content.count("ZTIN_SITE_7_GA4_CLIENT_ID="), 1)
            self.assertIn("ZTIN_SITE_7_GSC_REFRESH_TOKEN=fake/refresh", content)
            self.assertIn("ZTIN_SYNC_WORKER=1", content)

    def test_rejects_invalid_site_id_and_config_injection(self):
        for site, secret in [("0", "safe"), ("1\nOTHER=1", "safe"), ("1", "x\nBAD=1")]:
            with self.assertRaises(ValueError):
                credential_values(site, "client", secret, "refresh")

    def test_token_exchange_checks_granted_scope_and_refresh_token(self):
        valid = {"scope": " ".join(SCOPES), "refresh_token": "fake/refresh"}
        with patch("tools.connect_google.urlopen", return_value=BytesIO(json.dumps(valid).encode())) as transport:
            self.assertEqual(exchange_code("code", "client", "secret", "verifier"), "fake/refresh")
            request = transport.call_args.args[0]
            self.assertEqual(request.full_url, "https://oauth2.googleapis.com/token")
            self.assertIn(b"code_verifier=verifier", request.data)
        for invalid in [{"scope": SCOPES[0], "refresh_token": "fake"}, {"scope": " ".join(SCOPES)}]:
            with patch("tools.connect_google.urlopen", return_value=BytesIO(json.dumps(invalid).encode())):
                with self.assertRaises(RuntimeError):
                    exchange_code("code", "client", "secret", "verifier")

if __name__ == "__main__":
    unittest.main()
