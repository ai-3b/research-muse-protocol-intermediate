#!/usr/bin/env python3
"""AI 3B Research — muse-protocol intermediate (Lab only).

Clean-room intermediate build: protocol registration flow (documented
behaviour) plus the lifecycle features Spearworks lacks and reg-muse-ai
has: temp-mail inbox, SQLite account/cookie store, cookie health check,
relogin, proxy pool with bad-proxy retirement, invite chain, lanes and a
localhost cookie dashboard.

Research/lab use only. Not for production or commercial use.
Secrets (cookie, mailbox secret, proxy password) stay on the Lab machine:
never print them, never commit config.json / accounts.db / proxies.txt.
"""
import argparse
import json
import os
import random
import re
import secrets
import sqlite3
import string
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

BASE = "https://muse.ai"
AUTH = "https://auth.meta.com"


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


class LabError(Exception):
    """Business rejection / geo gate: batch must stop, not retry blindly."""


# ---------------------------------------------------------------- session
def make_session(proxy=None, impersonate="chrome142"):
    try:
        from curl_cffi import requests as creq
        s = creq.Session(impersonate=impersonate)
    except ImportError:
        import requests
        s = requests.Session()
        log("WARN curl_cffi missing, falling back to requests (fingerprint differs)")
    if proxy:
        s.proxies = {"http": proxy, "https": proxy}
    return s


def cookie_header(session):
    try:
        items = session.cookies.get_dict()
    except Exception:
        items = {}
    return "; ".join(f"{k}={v}" for k, v in items.items())


# ---------------------------------------------------------------- protocol
class ProtocolClient:
    """Documented muse.ai native-auth flow, reimplemented clean-room."""

    def __init__(self, proxy=None, lang="ja", impersonate="chrome142", session=None):
        self.s = session or make_session(proxy, impersonate)
        self.lang = lang
        self.csrf = None
        self.vm_id = None
        self.disclosure = {}

    def _headers(self, extra=None):
        h = {"Accept-Language": self.lang}
        if self.csrf:
            h["X-Hatch-CSRF-Token"] = self.csrf
        if extra:
            h.update(extra)
        return h

    def _post(self, url, payload, stage):
        r = self.s.post(url, json=payload, headers=self._headers(), timeout=30)
        if r.status_code >= 400:
            raise LabError(f"{stage} HTTP {r.status_code}: {r.text[:200]}")
        try:
            return r.json()
        except Exception:
            return {}

    def open_home(self):
        r = self.s.get(BASE + "/", headers=self._headers(), timeout=30)
        if r.status_code >= 400:
            raise LabError(f"open_home HTTP {r.status_code}")
        return r.text

    def restart(self):
        data = self._post(BASE + "/api/auth/native/restart", {"resume": False}, "restart")
        self.csrf = data.get("csrf_token") or self.csrf
        return data

    def send_otp(self, email):
        return self._post(BASE + "/api/auth/native/send-otp", {"email": email}, "send-otp")

    def confirm_otp(self, code):
        return self._post(BASE + "/api/auth/native/confirm-otp", {
            "otp_code": code,
            "remember_device": True,
            "supports_muse_link_transparency": True,
        }, "confirm-otp")

    def register_completion(self, dob, first_name, last_name, tos_version=""):
        payload = {
            "date_of_birth": dob,
            "first_name": first_name,
            "last_name": last_name,
            "remember_device": True,
        }
        if tos_version:
            payload["tos_content_version"] = tos_version
        return self._post(BASE + "/api/auth/native/register-completion",
                          payload, "register-completion")

    def activate_session(self, frl_access_token):
        """Session bootstrap; parses geo gate + dynamic disclosure."""
        r = self.s.post(AUTH + "/hatch/session/bootstrap/",
                        data={"frl_access_token": frl_access_token},
                        headers=self._headers(), timeout=30)
        html = r.text or ""
        dest = None
        m = re.search(r'resolvedDestination\\?"?\s*[:=]\s*\\?"([a-z_]+)', html)
        if m:
            dest = m.group(1)
        geo = bool(re.search(r'isGeoGated\\?"?\s*[:=]\s*true', html))
        dm = re.search(r'disclosureText\\?"?\s*[:=]\s*\\?"([^"\\]{1,500})', html)
        vm = re.search(r'disclosureVersion\\?"?\s*[:=]\s*\\?"([^"\\]{1,80})', html)
        self.disclosure = {
            "resolved_destination": dest,
            "is_geo_gated": geo,
            "disclosure_text": dm.group(1) if dm else "",
            "disclosure_version": vm.group(1) if vm else "",
        }
        mid = re.search(r'vmId[\\"]*:[\\"]*([0-9a-fA-F-]{36})', html)
        if mid:
            self.vm_id = mid.group(1)
        if dest == "waitlist" or geo:
            raise LabError("region_waitlist: account registered but geo-gated")
        return self.disclosure

    def accept_tos(self):
        payload = {
            "disclosure_text": self.disclosure.get("disclosure_text", ""),
            "disclosure_version": self.disclosure.get("disclosure_version", ""),
        }
        return self._post(BASE + "/api/hatch/accept-tos", payload, "accept-tos")

    def is_live(self):
        r = self.s.get(BASE + "/api/hatch/invite", headers=self._headers(), timeout=30)
        return r.status_code == 200

    def wake_vm(self):
        if not self.vm_id:
            html = self.open_home()
            m = re.search(r'vmId[\\"]*:[\\"]*([0-9a-fA-F-]{36})', html)
            self.vm_id = m.group(1) if m else None
        payload = {"wake_trigger": "mount", "open_id": str(uuid.uuid4()),
                   "away_ms": 0, "vm_id": self.vm_id}
        self._post(BASE + "/api/hatch/vm/wake", payload, "vm-wake")
        return self.vm_id

    def stateful_sharing(self):
        try:
            return self._post(BASE + "/api/hatch/stateful-sharing", {}, "stateful-sharing")
        except LabError as e:
            log(f"stateful-sharing skipped: {e}")
            return {}

    def redeem(self, code):
        data = self._post(BASE + "/api/hatch/invite-code/redeem",
                          {"code": code}, "redeem")
        status = data.get("redemptionStatus") or data.get("reason") or ""
        return status == "redeemed", status

    def own_code(self):
        data = self._post(BASE + "/api/hatch/invite", {}, "own-code")
        return data.get("code", "")

    def session_cookie(self):
        return cookie_header(self.s)


def random_dob():
    year = random.randint(1985, 2002)
    return f"{year}-{random.randint(1,12):02d}-{random.randint(1,28):02d}"


# ---------------------------------------------------------------- temp mail
class MailTm:
    """mail.tm temp inbox: create, then poll for the newest OTP code."""

    API = "https://api.mail.tm"

    def __init__(self):
        self.s = make_session()
        self.address = None
        self.password = None
        self.token = None

    def create(self):
        domains = self.s.get(self.API + "/domains", timeout=30).json()
        members = domains.get("hydra:member") or domains.get("member") or []
        if not members:
            raise LabError("mail.tm: no domain available")
        domain = members[0]["domain"]
        name = "lab" + "".join(secrets.choice(string.ascii_lowercase + string.digits)
                               for _ in range(10))
        self.address = f"{name}@{domain}"
        self.password = secrets.token_urlsafe(16)
        r = self.s.post(self.API + "/accounts",
                        json={"address": self.address, "password": self.password},
                        timeout=30)
        if r.status_code >= 400:
            raise LabError(f"mail.tm create HTTP {r.status_code}")
        r = self.s.post(self.API + "/token",
                        json={"address": self.address, "password": self.password},
                        timeout=30)
        self.token = r.json().get("token")
        return self.address, self.password

    def wait_otp(self, since_ts, timeout_s=180):
        """Idempotent: only a code from a message newer than since_ts."""
        deadline = time.time() + timeout_s
        headers = {"Authorization": f"Bearer {self.token}"}
        while time.time() < deadline:
            r = self.s.get(self.API + "/messages", headers=headers, timeout=30)
            members = (r.json().get("hydra:member") or []) if r.status_code == 200 else []
            for msg in members:
                created = msg.get("createdAt", "")
                try:
                    ts = datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()
                except Exception:
                    ts = 0
                if ts < since_ts - 5:
                    continue
                detail = self.s.get(f"{self.API}/messages/{msg['id']}",
                                    headers=headers, timeout=30).json()
                text = (detail.get("text") or "") + " " + (detail.get("subject") or "")
                m = re.search(r"\b(\d{6})\b", text)
                if m:
                    return m.group(1)
            time.sleep(3)
        raise LabError("mail.tm: OTP timeout")


# ---------------------------------------------------------------- store
class Store:
    """SQLite account + cookie vault (reg-muse-ai lifecycle, local only)."""

    def __init__(self, path="accounts.db"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.db.execute("""CREATE TABLE IF NOT EXISTS accounts(
            email TEXT PRIMARY KEY, mailbox_secret TEXT, cookie TEXT,
            invite_code TEXT, created_at TEXT, last_check TEXT,
            status TEXT, note TEXT)""")
        self.db.commit()

    def save(self, email, secret, cookie, invite_code, note=""):
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO accounts VALUES (?,?,?,?,?,?,?,?)",
                (email, secret, cookie, invite_code, now_iso(), "", "unchecked", note))
            self.db.commit()

    def update_cookie(self, email, cookie):
        with self.lock:
            self.db.execute("UPDATE accounts SET cookie=?, last_check=?, status='live' "
                            "WHERE email=?", (cookie, now_iso(), email))
            self.db.commit()

    def mark(self, email, status):
        with self.lock:
            self.db.execute("UPDATE accounts SET status=?, last_check=? WHERE email=?",
                            (status, now_iso(), email))
            self.db.commit()

    def all(self):
        cur = self.db.execute("SELECT email,invite_code,created_at,last_check,status "
                              "FROM accounts ORDER BY created_at")
        return [dict(zip(["email", "invite_code", "created_at", "last_check", "status"], r))
                for r in cur.fetchall()]

    def get(self, email):
        cur = self.db.execute("SELECT email,mailbox_secret,cookie,invite_code "
                              "FROM accounts WHERE email=?", (email,))
        r = cur.fetchone()
        return dict(zip(["email", "mailbox_secret", "cookie", "invite_code"], r)) if r else None


# ---------------------------------------------------------------- proxy pool
class ProxyPool:
    """Sticky rotation with bad-proxy retirement (reg-muse-ai semantics)."""

    def __init__(self, pool_file="proxies.txt", bad_file="bad-proxies.txt",
                 max_per_ip=6):
        self.pool_file, self.bad_file = pool_file, bad_file
        self.max_per_ip = max_per_ip
        self.lock = threading.Lock()
        self.bad = set(self._read(bad_file))
        self.lines = [l for l in self._read(pool_file) if l not in self.bad]
        self.used = {}
        self.idx = 0

    @staticmethod
    def _read(path):
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [l.strip() for l in f if l.strip() and not l.startswith("#")]

    @staticmethod
    def to_url(line):
        if line.startswith("http"):
            return line
        parts = line.split(":")
        if len(parts) == 4:
            host, port, user, pw = parts
            return f"http://{user}:{pw}@{host}:{port}"
        return f"http://{line}"

    @staticmethod
    def label(line):
        parts = line.split(":")
        return ":".join(parts[:2]) if len(parts) >= 2 else "proxy"

    def claim(self):
        with self.lock:
            for _ in range(len(self.lines)):
                line = self.lines[self.idx % len(self.lines)]
                self.idx += 1
                if self.used.get(line, 0) < self.max_per_ip:
                    return line
            return None

    def success(self, line):
        with self.lock:
            self.used[line] = self.used.get(line, 0) + 1

    def retire(self, line, reason):
        with self.lock:
            if line in self.lines:
                self.lines.remove(line)
            self.bad.add(line)
            with open(self.bad_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        log(f"proxy {self.label(line)} retired: {reason}")


# ---------------------------------------------------------------- flows
def register_one(cfg, store, proxy_line=None, redeem_code="", email=None,
                 mailbox_secret="", otp_provider=None):
    """One account end to end. Returns own invite code."""
    proxy = ProxyPool.to_url(proxy_line) if proxy_line else cfg.get("proxy")
    client = ProtocolClient(proxy=proxy, lang=cfg.get("lang", "ja"),
                            impersonate=cfg.get("impersonate", "chrome142"))
    mail = None
    if not email:
        if cfg.get("temp_mail", "mailtm") == "mailtm":
            mail = MailTm()
            email, mailbox_secret = mail.create()
            log(f"temp inbox created: {email}")
        else:
            email = cfg["email"]
    log(f"[1] open home {email}")
    client.open_home()
    log("[2] restart")
    client.restart()
    log("[3] send OTP")
    since = time.time()
    client.send_otp(email)
    if mail:
        code = mail.wait_otp(since)
    elif otp_provider:
        code = otp_provider(email)
    else:
        code = input("Nhap ma xac minh 6 so: ").strip()
    log("[4] confirm OTP")
    confirm = client.confirm_otp(code)
    tos_version = ((confirm.get("tos") or {}).get("content_version")
                   or cfg.get("tos_content_version", ""))
    log("[5] register completion")
    data = client.register_completion(
        cfg.get("date_of_birth") or random_dob(),
        cfg.get("first_name", "Lab"), cfg.get("last_name", "Research"),
        tos_version)
    token = (data.get("auth_meta_session") or {}).get("frl_access_token", "")
    log("[6] session bootstrap")
    onboarding = client.activate_session(token)
    log(f"    resolved_destination={onboarding.get('resolved_destination')} "
        f"disclosure={onboarding.get('disclosure_version')}")
    log("[7] accept TOS")
    client.accept_tos()
    live = client.is_live()
    log(f"    invite check: {'200 live' if live else 'not live'}")
    if not live:
        raise LabError("account created but invite check not live")
    log("[8] wake VM")
    client.wake_vm()
    client.stateful_sharing()
    own = ""
    if redeem_code:
        ok, reason = client.redeem(redeem_code)
        log(f"[9] redeem: {ok} / {reason}")
    try:
        own = client.own_code()
    except LabError as e:
        log(f"own code unavailable: {e}")
    cookie = client.session_cookie()
    store.save(email, mailbox_secret, cookie, own,
               note=f"proxy={ProxyPool.label(proxy_line) if proxy_line else 'direct'}")
    log(f"saved {email} cookie_len={len(cookie)} own_code={'yes' if own else 'no'}")
    return own


def run_batch(cfg, count):
    """Lanes + invite chain + stop-on-business-rejection (both parents)."""
    store = Store(cfg.get("db", "accounts.db"))
    pool = ProxyPool(cfg.get("proxy_file", "proxies.txt"),
                     cfg.get("bad_proxy_file", "bad-proxies.txt"),
                     max_per_ip=cfg.get("max_per_ip", 6))
    if cfg.get("proxy") and not pool.lines:
        pool.lines = [cfg["proxy"]]
    workers = max(1, min(cfg.get("workers", 1), count))
    chain = {"code": cfg.get("invite_code", "")}
    single = bool(cfg.get("single_invite_code"))
    stop = threading.Event()
    results = {"ok": 0, "failed": 0, "stopped": False, "reason": ""}
    lock = threading.Lock()

    def lane(n):
        for _ in range(n):
            if stop.is_set():
                return
            line = pool.claim() if pool.lines else None
            if pool.lines and line is None:
                with lock:
                    results.update(stopped=True, reason="proxy pool exhausted")
                stop.set()
                return
            try:
                own = register_one(cfg, store, proxy_line=line,
                                   redeem_code=chain["code"])
                if line:
                    pool.success(line)
                with lock:
                    results["ok"] += 1
                    if own and not single:
                        chain["code"] = own
            except LabError as e:
                msg = str(e)
                if line and ("region_waitlist" in msg or "403" in msg):
                    pool.retire(line, msg[:80])
                with lock:
                    results["failed"] += 1
                    results.update(stopped=True, reason=msg[:200])
                stop.set()  # business rejection: stop whole batch
                log(f"BATCH STOP: {msg}")
                return
            except Exception as e:  # transport error before OTP: count + stop
                with lock:
                    results["failed"] += 1
                    results.update(stopped=True, reason=f"transport: {e}"[:200])
                stop.set()
                log(f"BATCH STOP transport: {e}")
                return

    per = [count // workers + (1 if i < count % workers else 0)
           for i in range(workers)]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(lane, per))
    log("batch_summary " + json.dumps(results))
    return results


def check_cookie(store, email, proxy=None):
    row = store.get(email)
    if not row or not row["cookie"]:
        return "no-cookie"
    s = make_session(proxy)
    r = s.get(BASE + "/api/hatch/invite",
              headers={"Cookie": row["cookie"]}, timeout=30)
    status = "live" if r.status_code == 200 else f"dead-{r.status_code}"
    store.mark(email, status)
    return status


def relogin(cfg, store, email):
    """Refresh cookie via OTP only: no proxy, no card, no invite."""
    row = store.get(email)
    client = ProtocolClient(lang=cfg.get("lang", "ja"))
    client.open_home()
    client.restart()
    since = time.time()
    client.send_otp(email)
    code = input(f"Ma xac minh cho {email}: ").strip()
    data = client.confirm_otp(code)
    token = (data.get("auth_meta_session") or {}).get("frl_access_token", "")
    if token:
        client.activate_session(token)
        client.accept_tos()
    cookie = client.session_cookie()
    if cookie:
        store.update_cookie(email, cookie)
        log(f"relogin ok {email} cookie_len={len(cookie)}")
        return True
    log(f"relogin failed {email}: no cookie (since={since})")
    return False


# ---------------------------------------------------------------- dashboard
def cookie_web(store, port=8765):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs, urlparse

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/check":
                email = parse_qs(u.query).get("email", [""])[0]
                if email:
                    check_cookie(store, email)
                self.send_response(302)
                self.send_header("Location", "/")
                self.end_headers()
                return
            rows = "".join(
                f"<tr><td>{r['email']}</td><td>{r['status']}</td>"
                f"<td>{r['created_at']}</td><td>{r['last_check']}</td>"
                f"<td>{'yes' if r['invite_code'] else 'no'}</td>"
                f"<td><a href='/check?email={r['email']}'>Check</a></td></tr>"
                for r in store.all())
            body = ("<meta charset=utf-8><title>Lab cookie store</title>"
                    "<h2>Lab cookie store (localhost only)</h2>"
                    "<table border=1 cellspacing=0 cellpadding=6><tr><th>Email</th>"
                    "<th>Status</th><th>Created</th><th>Last check</th>"
                    f"<th>Invite</th><th></th></tr>{rows}</table>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

    log(f"cookie dashboard http://127.0.0.1:{port} (Ctrl+C to stop)")
    HTTPServer(("127.0.0.1", port), H).serve_forever()


# ---------------------------------------------------------------- smoke
class _Resp:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code, self._p, self.text = status, payload or {}, text

    def json(self):
        return self._p


class _FakeSession:
    """Offline mock: proves flow wiring without touching the network."""

    def __init__(self):
        self.calls = []
        self.cookies = type("C", (), {"get_dict": lambda s: {"hatch_sess": "x" * 40}})()

    def get(self, url, **kw):
        self.calls.append(("GET", url))
        if url.endswith("/api/hatch/invite"):
            return _Resp(200, {"ok": True})
        return _Resp(200, {}, 'vmId":"123e4567-e89b-12d3-a456-426614174000"')

    def post(self, url, json=None, data=None, **kw):
        self.calls.append(("POST", url))
        if url.endswith("/restart"):
            return _Resp(201, {"csrf_token": "csrf-test"})
        if url.endswith("/confirm-otp"):
            assert json["supports_muse_link_transparency"] is True
            return _Resp(200, {"registration_state": "completion_required",
                               "tos": {"content_version": "v-test"}})
        if url.endswith("/register-completion"):
            return _Resp(200, {"auth_meta_session": {
                "frl_access_token": "tok-test", "frl_account_id": "1"}})
        if url.endswith("/bootstrap/"):
            return _Resp(200, {}, 'resolvedDestination":"home" '
                                  'disclosureVersion":"HATCH_ROW_v0" '
                                  'vmId":"123e4567-e89b-12d3-a456-426614174000"')
        if url.endswith("/invite-code/redeem"):
            return _Resp(200, {"redemptionStatus": "redeemed"})
        if url.endswith("/api/hatch/invite"):
            return _Resp(200, {"code": "ABC123"})
        return _Resp(200, {})


def smoke():
    import tempfile
    cfg = {"temp_mail": "manual", "email": "lab@example.com", "lang": "ja"}
    store = Store(os.path.join(tempfile.mkdtemp(), "t.db"))
    fake = _FakeSession()
    orig = globals()["ProtocolClient"]
    globals()["ProtocolClient"] = lambda **kw: orig(session=fake, **{
        k: v for k, v in kw.items() if k in ("lang",)})
    try:
        own = register_one(cfg, store, redeem_code="XYZ789",
                           email="lab@example.com",
                           otp_provider=lambda e: "123456")
    finally:
        globals()["ProtocolClient"] = orig
    assert own == "ABC123", own
    assert store.get("lab@example.com")["invite_code"] == "ABC123"
    pool = ProxyPool("/nonexistent", "/nonexistent")
    assert ProxyPool.to_url("h:8080:u:p") == "http://u:p@h:8080"
    assert ProxyPool.label("h:8080:u:p") == "h:8080"
    print("SMOKE OK", len(fake.calls), "calls")
    return True


# ---------------------------------------------------------------- main
def load_cfg(path):
    if not os.path.exists(path):
        raise SystemExit(f"Missing {path}: copy config.example.json first")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv=None):
    ap = argparse.ArgumentParser(description="AI 3B Research intermediate (Lab only)")
    ap.add_argument("--config", default="config.json")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("register", help="one account")
    b = sub.add_parser("batch", help="N accounts with lanes/invite chain")
    b.add_argument("count", type=int)
    sub.add_parser("check-all", help="cookie health for every stored account")
    r = sub.add_parser("relogin", help="refresh one cookie via OTP")
    r.add_argument("email")
    sub.add_parser("cookie-web", help="localhost dashboard")
    sub.add_parser("smoke", help="offline mock self-test, no network")
    args = ap.parse_args(argv)
    if args.cmd == "smoke":
        smoke()
        return
    cfg = load_cfg(args.config)
    store = Store(cfg.get("db", "accounts.db"))
    if args.cmd == "register":
        register_one(cfg, store, redeem_code=cfg.get("invite_code", ""))
    elif args.cmd == "batch":
        run_batch(cfg, args.count)
    elif args.cmd == "check-all":
        for row in store.all():
            print(row["email"], check_cookie(store, row["email"]))
    elif args.cmd == "relogin":
        relogin(cfg, store, args.email)
    elif args.cmd == "cookie-web":
        cookie_web(store, cfg.get("cookie_web_port", 8765))


if __name__ == "__main__":
    main()
