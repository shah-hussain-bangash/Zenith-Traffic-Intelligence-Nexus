"""Local, interactive Google OAuth setup for ZTIN; no tokens are displayed."""
import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import secrets
import tempfile
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

REDIRECT = "http://127.0.0.1:8765/oauth/callback"
SCOPES = (
    "https://www.googleapis.com/auth/analytics.readonly",
    "https://www.googleapis.com/auth/webmasters.readonly",
)
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
APP_ENV = Path(__file__).resolve().parents[1] / ".env.local"

def make_authorization(client_id, state, verifier, scopes=SCOPES):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code",
        "scope": " ".join(scopes), "access_type": "offline", "prompt": "consent select_account",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })

def credential_values(site_id, client_id, client_secret, refresh_token):
    if not re.fullmatch(r"[1-9][0-9]{0,9}", str(site_id)):
        raise ValueError("Invalid numeric ZTIN website ID")
    if not all(isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9._/~+-]+", v)
               for v in (client_id, client_secret, refresh_token)):
        raise ValueError("A credential has an unsupported format; no file was changed.")
    result = {"ZTIN_SYNC_WORKER": "1"}
    for provider in ("GA4", "GSC"):
        prefix = f"ZTIN_SITE_{site_id}_{provider}_"
        for key, value in (("CLIENT_ID", client_id), ("CLIENT_SECRET", client_secret), ("REFRESH_TOKEN", refresh_token)):
            result[prefix + key] = value
    return result

def update_env(path, values):
    # Preserve other sites, settings and comments; replace only exact keys.
    if path.is_symlink():
        raise ValueError("Refusing to write a symlinked configuration file.")
    previous = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    lines = []
    for line in previous.splitlines():
        key = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if key and key.group(1) in values:
            continue
        lines.append(line)
    lines += ["", "# ZTIN Google OAuth local configuration", *[f"{k}={v}" for k,v in values.items()]]
    fd, temporary = tempfile.mkstemp(prefix=".env.local.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
            output.write("\n".join(lines) + "\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

def receive_code(client_id, state, verifier, timeout=300, scopes=SCOPES):
    result = {}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            # OAuth authorization code is sensitive. Never log request paths.
            return
        def answer(self, code, message):
            body = message.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == "/done":
                self.answer(200, "Authorization received. Close this page and return to the ZTIN terminal.")
                return
            if parsed.path != "/oauth/callback":
                self.answer(404, "Not found.")
                return
            params = parse_qs(parsed.query)
            received_state = params.get("state", [""])[0]
            if not secrets.compare_digest(received_state, state):
                self.answer(400, "Authorization state mismatch.")
                return
            if "error" in params or not params.get("code"):
                result["error"] = True
            else:
                result["code"] = params["code"][0]
            self.send_response(303)
            self.send_header("Location", "/done")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
    with HTTPServer(("127.0.0.1", 8765), Handler) as server:
        server.timeout = 0.5
        if not webbrowser.open(make_authorization(client_id, state, verifier, scopes)):
            raise RuntimeError("Browser could not be opened. Set your default browser and retry.")
        print("Choose the authorized Google test user and approve only the requested read-only scopes.")
        deadline = time.monotonic() + timeout
        while not result and time.monotonic() < deadline:
            server.handle_request()
        if result:
            # Allow the browser to follow the redirect, with no secrets in its final URL.
            server.handle_request()
    if not result.get("code"):
        raise RuntimeError("Authorization declined or timed out. No configuration was written.")
    return result["code"]

def exchange_code(code, client_id, client_secret, verifier, scopes=SCOPES):
    data = urlencode({"code": code, "client_id": client_id, "client_secret": client_secret,
                      "redirect_uri": REDIRECT, "grant_type": "authorization_code",
                      "code_verifier": verifier}).encode("ascii")
    req = Request(TOKEN_ENDPOINT, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urlopen(req, timeout=30) as response:
        result = json.load(response)
    granted = set(result.get("scope", "").split())
    if granted != set(scopes):
        raise RuntimeError("Google did not grant exactly the requested read-only permissions.")
    refresh = result.get("refresh_token")
    if not isinstance(refresh, str) or not refresh:
        raise RuntimeError("No refresh token was returned. Revoke the old app grant and retry.")
    return refresh

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--qa",action="store_true",help="Configure dedicated QA property read-only report verification")
    args=parser.parse_args()
    print("ZTIN local Google setup. Never share the terminal, credentials, or authorization URL.")
    print("Register this exact redirect URI on your Google web OAuth client:", REDIRECT)
    site_id = "1" if args.qa else input("Numeric ZTIN website ID (from /api/sites): ").strip()
    client_id = input("Google OAuth client ID: ").strip()
    secret = getpass.getpass("New Google OAuth client secret (hidden): ").strip()
    # Validate format before any authorization request.
    credential_values(site_id, client_id, secret, "placeholder")
    if not client_id.endswith(".apps.googleusercontent.com"):
        raise ValueError("Expected a Google OAuth client ID.")
    answer = input("Authorize read-only GA4 QA verification only? [y/N]: " if args.qa else "Authorize read-only GA4 and Search Console data for this ZTIN site and enable the local sync worker? [y/N]: ")
    if answer.lower().strip() != "y":
        print("Cancelled. Nothing changed.")
        return
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    scopes=(SCOPES[0],) if args.qa else SCOPES
    code = receive_code(client_id, state, verifier, scopes=scopes)
    refresh = exchange_code(code, client_id, secret, verifier, scopes=scopes)
    values=credential_values(site_id,client_id,secret,refresh)
    if args.qa:
        values={"ZTIN_QA_GA4_READ_ENABLED":"1",**{"ZTIN_QA_GA4_READ_"+key:values["ZTIN_SITE_1_GA4_"+key]
                 for key in ("CLIENT_ID","CLIENT_SECRET","REFRESH_TOKEN")}}
    update_env(APP_ENV, values)
    print("Google OAuth credentials saved in the private .env.local file. No secrets printed.")
    print("Recreate Docker and use Verify GA4 receipt in the QA lab." if args.qa else "Recreate Docker and enable each provider in Scheduled analytics. The first live report must still be verified.")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.")
        raise SystemExit(1)
    except Exception:
        # Never print exception objects or raw provider responses: they can include secrets.
        print("Google setup did not finish. Check the redirect URI, consent, credentials, local port 8765 and network; then retry.")
        raise SystemExit(1)
