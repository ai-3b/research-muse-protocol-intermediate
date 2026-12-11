"""Offline US proxy pool smoke: exit-country gate with mock fetcher."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from musepy.proxy_pool import ProxyPool


def run():
    d = tempfile.mkdtemp()
    pool_file = os.path.join(d, "proxies.txt")
    bad_file = os.path.join(d, "bad-proxies.txt")
    with open(pool_file, "w") as f:
        f.write("us1.example:8080:u:p\njp1.example:8080:u:p\ndead.example:8080:u:p\n")
    exits = {
        "http://u:p@us1.example:8080": {"ip": "203.0.113.1", "country": "US",
                                        "city": "Los Angeles"},
        "http://u:p@jp1.example:8080": {"ip": "203.0.113.2", "country": "JP",
                                        "city": "Tokyo"},
    }

    def fetcher(url, proxy_url):
        if proxy_url in exits:
            return exits[proxy_url]
        raise RuntimeError("unreachable")

    pool = ProxyPool(pool_file, bad_file, required_country="US")
    kept, retired = pool.verify_pool(fetcher=fetcher)
    assert len(kept) == 1 and kept[0][1]["country"] == "US", kept
    assert len(retired) == 2, retired
    assert pool.lines == ["us1.example:8080:u:p"], pool.lines
    bad = open(bad_file).read()
    assert "jp1.example" in bad and "dead.example" in bad
    # Cache: second check does not refetch.
    calls = []
    pool.check_exit("us1.example:8080:u:p",
                    fetcher=lambda u, p: calls.append(1) or {})
    assert calls == []
    print("PROXY POOL SMOKE OK kept=1 retired=2")
    return True


if __name__ == "__main__":
    run()
