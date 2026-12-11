"""SQLite account/cookie store (lifecycle layer from reg-muse-ai pattern)."""
import sqlite3
import threading

from .client import now_iso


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

