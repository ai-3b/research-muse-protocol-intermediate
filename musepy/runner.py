"""Registration/batch scheduling, cookie check and relogin."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .client import BASE, LabError, ProtocolClient, log, make_session, random_dob
from .otp import MailTm
from .proxy_pool import ProxyPool
from .store import Store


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
                     max_per_ip=cfg.get("max_per_ip", 6),
                     required_country=cfg.get("proxy_country", "US")
                     if cfg.get("require_proxy_country", cfg.get("require_us_proxy", True)) else "")
    if cfg.get("require_proxy_country", cfg.get("require_us_proxy", True)) and pool.lines:
        kept, retired = pool.verify_pool()
        log(f"US proxy gate: kept {len(kept)}, retired {len(retired)}")
        if not kept:
            raise LabError("no US-exit proxy left in pool; batch not started")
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

