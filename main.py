"""CLI entry: register / batch / check-all / relogin / cookie-web / smoke."""
import argparse

from example_register import load_config
from musepy.cookie_web import cookie_web
from musepy.runner import check_cookie, register_one, relogin, run_batch
from musepy.store import Store


def main(argv=None):
    ap = argparse.ArgumentParser(description="AI 3B Research intermediate (Lab only)")
    ap.add_argument("--config", default="config.json")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("register")
    b = sub.add_parser("batch")
    b.add_argument("count", type=int)
    sub.add_parser("check-all")
    r = sub.add_parser("relogin")
    r.add_argument("email")
    sub.add_parser("cookie-web")
    sub.add_parser("proxy-check", help="verify exit country of every pool proxy")
    sub.add_parser("smoke")
    args = ap.parse_args(argv)
    if args.cmd == "smoke":
        import test_runner_smoke
        test_runner_smoke.run()
        return
    cfg = load_config(args.config)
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
    elif args.cmd == "proxy-check":
        from musepy.proxy_pool import ProxyPool
        pool = ProxyPool(cfg.get("proxy_file", "proxies.txt"),
                         cfg.get("bad_proxy_file", "bad-proxies.txt"),
                         max_per_ip=cfg.get("max_per_ip", 6),
                         required_country=cfg.get("proxy_country", "US"))
        if cfg.get("proxy") and not pool.lines:
            pool.lines = [cfg["proxy"]]
        kept, retired = pool.verify_pool()
        print(f"kept {len(kept)} retired {len(retired)}")
        for label, info in kept + retired:
            print(label, info)
    elif args.cmd == "cookie-web":
        cookie_web(store, cfg.get("cookie_web_port", 8765))


if __name__ == "__main__":
    main()
