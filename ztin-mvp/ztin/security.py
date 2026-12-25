"""Optional local account hardening. SMTP credentials are environment-only."""
import base64
import hashlib
import hmac
import os
import secrets
import smtplib
import ssl
import struct
import time
from email.message import EmailMessage
from urllib.parse import quote
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

SCHEMA="""
CREATE TABLE IF NOT EXISTS account_security(account_id INTEGER PRIMARY KEY REFERENCES accounts(id), email_verified INTEGER NOT NULL DEFAULT 0, email_hash TEXT, email_salt TEXT, email_expires INTEGER NOT NULL DEFAULT 0, email_attempts INTEGER NOT NULL DEFAULT 0, email_sent INTEGER NOT NULL DEFAULT 0, totp_secret TEXT, totp_pending TEXT, totp_pending_expires INTEGER NOT NULL DEFAULT 0, totp_last_step INTEGER NOT NULL DEFAULT -1);
"""

class Code(BaseModel):
    code: str = Field(pattern=r"^[0-9]{6}$")

class SecurityPassword(BaseModel):
    password: str = Field(min_length=12,max_length=128)

class ConfirmMFA(SecurityPassword,Code):
    pass

def smtp_ready():
    return bool(os.getenv("ZTIN_SMTP_HOST") and os.getenv("ZTIN_SMTP_FROM"))

def email_digest(salt,code):
    return hashlib.sha256((salt+code).encode()).hexdigest()

def send_email(address,code):
    if not smtp_ready():raise HTTPException(503,"SMTP not configured; email verification is unavailable")
    msg=EmailMessage()
    msg["Subject"]="Zenith Nexus email verification"
    msg["From"]=os.environ["ZTIN_SMTP_FROM"]
    msg["To"]=address
    msg.set_content("Your ZTIN verification code is "+code+". It expires in 10 minutes. If you did not request this, ignore it.")
    try:
        with smtplib.SMTP_SSL(os.environ["ZTIN_SMTP_HOST"],int(os.getenv("ZTIN_SMTP_PORT","465")),timeout=15,context=ssl.create_default_context()) as smtp:
            if os.getenv("ZTIN_SMTP_USER"):smtp.login(os.environ["ZTIN_SMTP_USER"],os.environ["ZTIN_SMTP_PASSWORD"])
            smtp.send_message(msg)
    except Exception:
        raise HTTPException(502,"Email delivery failed. Check local SMTP configuration") from None

def totp(secret,step):
    key=base64.b32decode(secret+"="*((-len(secret))%8))
    raw=hmac.new(key,struct.pack(">Q",step),hashlib.sha1).digest()
    i=raw[-1]&15
    return str((struct.unpack(">I",raw[i:i+4])[0]&0x7fffffff)%1000000).zfill(6)

def valid_step(secret,code,last=-1,stamp=None):
    if not code or not code.isascii() or not code.isdigit() or len(code)!=6:return None
    step=int(time.time() if stamp is None else stamp)//30
    for candidate in (step-1,step,step+1):
        if candidate>last and candidate>=0 and hmac.compare_digest(totp(secret,candidate),code):return candidate
    return None

def login_mfa(c,account_id,code):
    row=c.execute("SELECT totp_secret,totp_last_step FROM account_security WHERE account_id=?",(account_id,)).fetchone()
    if not row or not row["totp_secret"]:return True
    step=valid_step(row["totp_secret"],code,row["totp_last_step"])
    if step is None:return False
    return bool(c.execute("UPDATE account_security SET totp_last_step=? WHERE account_id=? AND totp_last_step<?",(step,account_id,step)).rowcount)

def recovery_reset(c,account_id):
    c.execute("UPDATE account_security SET totp_secret=NULL,totp_pending=NULL,totp_last_step=-1,totp_pending_expires=0 WHERE account_id=?",(account_id,))

def install(app,db,log,require_user,password_matches,now):
    with db() as c:c.executescript(SCHEMA)
    def ensure(c,user_id):
        c.execute("INSERT OR IGNORE INTO account_security(account_id) VALUES(?)",(user_id,))
        return c.execute("SELECT * FROM account_security WHERE account_id=?",(user_id,)).fetchone()
    def check_password(c,user_id,p):
        row=c.execute("SELECT password_hash,email FROM accounts WHERE id=?",(user_id,)).fetchone()
        if not password_matches(p,row["password_hash"]):raise HTTPException(401,"Password incorrect")
        return row

    @app.get("/api/security")
    async def security_status(user_id:int=Depends(require_user)):
        with db() as c:
            row=ensure(c,user_id)
            return {"email_verified":bool(row["email_verified"]),"smtp_configured":smtp_ready(),"mfa_enabled":bool(row["totp_secret"])}

    @app.post("/api/security/email/send")
    async def email_send(user_id:int=Depends(require_user)):
        with db() as c:
            row=ensure(c,user_id)
            stamp=int(time.time())
            if row["email_verified"]:raise HTTPException(409,"Email already verified")
            if stamp-row["email_sent"]<60:raise HTTPException(429,"Wait at least 60 seconds before requesting another code")
            address=c.execute("SELECT email FROM accounts WHERE id=?",(user_id,)).fetchone()[0]
            code=str(secrets.randbelow(1000000)).zfill(6)
            salt=secrets.token_hex(16)
            send_email(address,code)
            c.execute("UPDATE account_security SET email_hash=?,email_salt=?,email_expires=?,email_attempts=0,email_sent=? WHERE account_id=?",(email_digest(salt,code),salt,stamp+600,stamp,user_id))
            log(c,user_id,"security.email_challenge","Verification message requested")
        return {"sent":True}

    @app.post("/api/security/email/verify")
    async def email_verify(item:Code,user_id:int=Depends(require_user)):
        with db() as c:
            row=ensure(c,user_id)
            if not row["email_hash"] or row["email_expires"]<int(time.time()) or row["email_attempts"]>=5:
                raise HTTPException(409,"Request a new verification code")
            if not hmac.compare_digest(row["email_hash"],email_digest(row["email_salt"],item.code)):
                c.execute("UPDATE account_security SET email_attempts=email_attempts+1 WHERE account_id=?",(user_id,))
                c.commit()
                raise HTTPException(400,"Invalid verification code")
            c.execute("UPDATE account_security SET email_verified=1,email_hash=NULL,email_salt=NULL WHERE account_id=?",(user_id,))
            log(c,user_id,"security.email_verified","Email challenge completed")
        return {"verified":True}

    @app.post("/api/security/mfa/setup")
    async def mfa_setup(item:SecurityPassword,user_id:int=Depends(require_user)):
        with db() as c:
            account=check_password(c,user_id,item.password)
            row=ensure(c,user_id)
            if row["totp_secret"]:raise HTTPException(409,"MFA is already active")
            secret=base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
            c.execute("UPDATE account_security SET totp_pending=?,totp_pending_expires=? WHERE account_id=?",(secret,int(time.time())+600,user_id))
        return {"secret":secret,"uri":"otpauth://totp/"+quote("ZTIN:"+account["email"],safe="")+"?secret="+secret+"&issuer=ZTIN","expires_seconds":600}

    @app.post("/api/security/mfa/confirm")
    async def mfa_confirm(item:ConfirmMFA,user_id:int=Depends(require_user)):
        with db() as c:
            check_password(c,user_id,item.password)
            row=ensure(c,user_id)
            if row["totp_secret"] or not row["totp_pending"] or row["totp_pending_expires"]<int(time.time()):
                raise HTTPException(409,"Create a new authenticator setup")
            step=valid_step(row["totp_pending"],item.code)
            if step is None:raise HTTPException(400,"Authenticator code incorrect")
            c.execute("UPDATE account_security SET totp_secret=totp_pending,totp_pending=NULL,totp_pending_expires=0,totp_last_step=? WHERE account_id=?",(step,user_id))
            c.execute("DELETE FROM sessions WHERE account_id=?",(user_id,))
            log(c,user_id,"security.mfa_enabled","MFA enabled; all sessions revoked")
        return {"enabled":True,"sign_in_again":True}

    @app.post("/api/security/mfa/disable")
    async def mfa_disable(item:ConfirmMFA,user_id:int=Depends(require_user)):
        with db() as c:
            check_password(c,user_id,item.password)
            row=ensure(c,user_id)
            if not row["totp_secret"] or valid_step(row["totp_secret"],item.code,row["totp_last_step"]) is None:
                raise HTTPException(400,"Valid authenticator code required")
            recovery_reset(c,user_id)
            c.execute("DELETE FROM sessions WHERE account_id=?",(user_id,))
            log(c,user_id,"security.mfa_disabled","MFA disabled; all sessions revoked")
        return {"enabled":False,"sign_in_again":True}
