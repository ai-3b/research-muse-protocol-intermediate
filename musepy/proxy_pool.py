"""Sticky US proxy pool: exit-IP country verification + bad-proxy retirement."""
import os
import threading

from .client import log, make_session


class ProxyPool:
    """Sticky rotation with bad-proxy retirement (reg-muse-ai semantics)."""

    def __init__(self, pool_file="proxies.txt", bad_file="bad-proxies.txt",
                 max_per_ip=6, required_country="US"):
        self.pool_file, self.bad_file = pool_file, bad_file
        self.max_per_ip = max_per_ip
        self.lock = threading.Lock()
        self.bad = set(self._read(bad_file))
        self.lines = [l for l in self._read(pool_file) if l not in self.bad]
        self.used = {}
        self.idx = 0
        self.required_country = (required_country or "").upper()
        self.exit_cache = {}  # line -> {"ip":..., "country":..., "city":...}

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



    def check_exit(self, line, fetcher=None):
        """Resolve the real exit IP/country through this proxy (cached).

        fetcher(url, proxy_url) -> dict, injectable for offline tests.
        Default: ipinfo.io, fallback ip-api.com. Never logs credentials.
        """
        if line in self.exit_cache:
            return self.exit_cache[line]
        proxy_url = self.to_url(line)
        result = {"ip": "", "country": "", "city": ""}
        sources = [("https://ipinfo.io/json", "ip", "country", "city"),
                   ("http://ip-api.com/json", "query", "countryCode", "city")]
        for url, ip_k, cc_k, city_k in sources:
            try:
                if fetcher:
                    data = fetcher(url, proxy_url)
                else:
                    s = make_session(proxy_url)
                    data = s.get(url, timeout=20).json()
                if data.get(ip_k):
                    result = {"ip": data.get(ip_k, ""),
                              "country": (data.get(cc_k) or "").upper(),
                              "city": data.get(city_k, "")}
                    break
            except Exception as e:
                log(f"proxy {self.label(line)} exit check via {url} failed: {e}")
        self.exit_cache[line] = result
        return result

    def verify_pool(self, fetcher=None):
        """Retire every proxy whose exit country is not the required one.

        Returns (kept, retired) lists of (label, exit_info). This is the
        US-IP gate reg-muse-ai lacked: it trusted the pool to be US and
        only learned otherwise from the waitlist screen.
        """
        kept, retired = [], []
        for line in list(self.lines):
            info = self.check_exit(line, fetcher=fetcher)
            if self.required_country and info["country"] != self.required_country:
                self.retire(line, f"exit {info['country'] or 'unknown'} "
                                  f"!= {self.required_country}")
                retired.append((self.label(line), info))
            else:
                log(f"proxy {self.label(line)} exit {info['ip']} "
                    f"{info['country']} {info['city']} OK")
                kept.append((self.label(line), info))
        return kept, retired
