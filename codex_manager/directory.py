"""Local directory. The database holds only account metadata and fixed event text."""

import re
import sqlite3
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from .credentials import CredentialError, LoginSecret, normalize_totp, protect, unprotect
from .details import Details


def now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


_ADDRESS = re.compile(r"[^@\s<>\\,;:\x00-\x1f]+@(?:[\w-]+\.)+[\w-]+", re.UNICODE)


def email_key(value: str) -> str:
    return value.strip().lower()


@dataclass
class Preview:
    emails: list[str] = field(default_factory=list)
    invalid: list[int] = field(default_factory=list)
    duplicates: int = 0
    # Secrets for newly added emails and existing accounts, keyed by normalized email.
    # The dict fields and the LoginSecret values never include either secret in repr().
    logins: dict[str, LoginSecret] = field(default_factory=dict, repr=False)
    updates: dict[str, LoginSecret] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class ImportResult:
    added: int = 0
    updated: int = 0
    credentials: int = 0


def preview(lines: Iterable[str], existing: Iterable[str] = ()) -> Preview:
    seen = {email_key(v) for v in existing}
    existing_keys = set(seen)
    result = Preview()
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        # Never pass a raw line or either secret to the UI, events or logs.
        parts = line.lstrip("\ufeff").split("----")
        if len(parts) not in (1, 3):
            result.invalid.append(number)
            continue
        email = parts[0].strip()
        if len(email) > 254 or not _ADDRESS.fullmatch(email):
            result.invalid.append(number)
            continue
        secret = None
        if len(parts) == 3:
            password = parts[1]
            if not password or len(password) > 1024:
                result.invalid.append(number)
                continue
            try:
                totp = normalize_totp(parts[2])
            except ValueError:
                result.invalid.append(number)
                continue
            secret = LoginSecret(password, totp)
        key = email_key(email)
        if key in existing_keys:
            if secret is not None and key not in result.updates:
                result.updates[key] = secret
            else:
                result.duplicates += 1
            continue
        if key in seen:
            result.duplicates += 1
            # A later credential line can enrich an earlier plain email line.
            if secret is not None and key not in result.logins:
                result.logins[key] = secret
            continue
        seen.add(key)
        result.emails.append(email)
        if secret is not None:
            result.logins[key] = secret
    return result


STATUS = {
    "new": "待授权",
    "linked": "已授权",
    "choose": "待选择",
    "disabled": "已停用",
    "expired": "需重登",
    "error": "异常",
    "saved": "待生效",
    "unknown": "待核对",
}
WARNING = {"expired", "disabled", "error", "unknown", "saved", "choose"}


@dataclass(frozen=True)
class Account:
    id: int
    email: str
    group_name: str
    tags: str
    note: str
    remote_id: str
    state: str
    plan: str
    authorized_at: str
    synced_at: str
    details: Details = field(default_factory=Details)
    has_credentials: bool = False

    @property
    def can_authorize(self) -> bool:
        return self.state != "choose"


@dataclass(frozen=True)
class Credential:
    email: str
    id: str
    name: str
    plan: str
    state: str
    modified: str = ""
    details: Details = field(default_factory=Details)
    auth_index: str = field(default="", repr=False)
    account_id: str = field(default="", repr=False)


def match(records: list[Credential], bound_id: str) -> tuple[Credential | None, str]:
    if bound_id:
        same = [c for c in records if c.id == bound_id]
        if len(same) == 1:
            return same[0], same[0].state
        # A missing prior binding requires an explicit replacement.
        return None, "choose" if records else "unknown"
    if len(records) == 1:
        return records[0], records[0].state
    return None, "choose" if records else "new"


def group_remote(records: Iterable[Credential]) -> dict[str, list[Credential]]:
    groups: dict[str, list[Credential]] = {}
    for item in records:
        groups.setdefault(email_key(item.email), []).append(item)
    return groups


def totals(accounts: list[Account]) -> tuple[int, int, int, int]:
    counts = Counter(a.state for a in accounts)
    return len(accounts), counts["linked"], counts["new"], sum(counts[s] for s in WARNING)


class Directory:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS account (
                id INTEGER PRIMARY KEY, email TEXT NOT NULL, normalized TEXT NOT NULL UNIQUE,
                group_name TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS binding (
                account_id INTEGER REFERENCES account(id) ON DELETE CASCADE, server TEXT NOT NULL,
                remote_id TEXT NOT NULL, state TEXT NOT NULL, plan TEXT NOT NULL,
                authorized_at TEXT NOT NULL, synced_at TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '{}',
                PRIMARY KEY(account_id,server)
            );
            CREATE TABLE IF NOT EXISTS event (
                id INTEGER PRIMARY KEY, account_id INTEGER REFERENCES account(id) ON DELETE CASCADE,
                server TEXT NOT NULL, time TEXT NOT NULL, result TEXT NOT NULL, detail TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS preference (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS login_credential (
                account_id INTEGER PRIMARY KEY REFERENCES account(id) ON DELETE CASCADE,
                password BLOB NOT NULL, totp BLOB NOT NULL
            );
        """)
        if "details" not in {r[1] for r in self.db.execute("PRAGMA table_info(binding)")}:
            self.db.execute("ALTER TABLE binding ADD COLUMN details TEXT NOT NULL DEFAULT '{}'")
        if self.db.execute("PRAGMA user_version").fetchone()[0] == 0:
            # Older builds saved "light" on every default startup, even without a user choice.
            with self.db:
                self.db.execute(
                    "UPDATE preference SET value='system' WHERE name='theme' AND value='light'"
                )
                self.db.execute("PRAGMA user_version = 1")

    def accounts(self, server: str) -> list[Account]:
        rows = self.db.execute(
            """
            SELECT a.id,a.email,a.group_name,a.tags,a.note,
              coalesce(b.remote_id,''),coalesce(b.state,'new'),coalesce(b.plan,''),
              coalesce(b.authorized_at,''),coalesce(b.synced_at,''),b.details,
              EXISTS(SELECT 1 FROM login_credential c WHERE c.account_id=a.id)
            FROM account a LEFT JOIN binding b ON a.id=b.account_id AND b.server=?
            ORDER BY a.id DESC
        """,
            (server,),
        )
        return [
            Account(
                *row[:-2],
                details=Details.load(row[-2]),
                has_credentials=bool(row[-1]),
            )
            for row in rows
        ]

    def add(self, emails: Iterable[str], group: str = "") -> int:
        # Recheck at the persistence boundary, even for manual input.
        values = [
            (s, email_key(s), group.strip())
            for s in emails
            if "----" not in s and len(s) <= 254 and _ADDRESS.fullmatch(s)
        ]
        with self.db:
            return self.db.executemany(
                "INSERT OR IGNORE INTO account(email,normalized,group_name) VALUES(?,?,?)", values
            ).rowcount

    def import_accounts(self, result: Preview, group: str = "") -> ImportResult:
        """Persist a reviewed preview, including encrypted login credentials."""
        group = group.strip()
        entries = []
        for email in result.emails:
            normalized = email_key(email)
            if "----" in email or len(email) > 254 or not _ADDRESS.fullmatch(email):
                continue
            secret = result.logins.get(normalized)
            blobs = (
                (protect(secret.password, normalized, "password"),
                 protect(secret.totp, normalized, "totp"))
                if secret else None
            )
            entries.append((email, normalized, blobs))
        updates = []
        for normalized, secret in result.updates.items():
            if len(normalized) > 254 or not _ADDRESS.fullmatch(normalized):
                continue
            updates.append((
                normalized,
                protect(secret.password, normalized, "password"),
                protect(secret.totp, normalized, "totp"),
            ))

        added = updated = credentials = 0
        with self.db:
            for email, normalized, blobs in entries:
                cursor = self.db.execute(
                    "INSERT OR IGNORE INTO account(email,normalized,group_name) VALUES(?,?,?)",
                    (email, normalized, group),
                )
                if cursor.rowcount:
                    added += 1
                    account_id = cursor.lastrowid
                else:
                    row = self.db.execute(
                        "SELECT id FROM account WHERE normalized=?", (normalized,)
                    ).fetchone()
                    if row is None:
                        continue
                    account_id = row[0]
                    if blobs:
                        updated += 1
                if blobs:
                    self._save_credentials(account_id, *blobs)
                    credentials += 1
            for normalized, password, totp in updates:
                row = self.db.execute(
                    "SELECT id FROM account WHERE normalized=?", (normalized,)
                ).fetchone()
                if row is None:
                    continue
                self._save_credentials(row[0], password, totp)
                updated += 1
                credentials += 1
        return ImportResult(added, updated, credentials)

    def _save_credentials(self, account_id: int, password: bytes, totp: bytes):
        self.db.execute(
            """
            INSERT INTO login_credential(account_id,password,totp) VALUES(?,?,?)
            ON CONFLICT(account_id) DO UPDATE
            SET password=excluded.password, totp=excluded.totp
        """,
            (account_id, password, totp),
        )

    def login_credentials(self, account_id: int) -> tuple[str, str] | None:
        """Decrypt credentials immediately before an authorization task uses them."""
        row = self.db.execute(
            """
            SELECT a.normalized,c.password,c.totp
            FROM login_credential c JOIN account a ON a.id=c.account_id
            WHERE c.account_id=?
        """,
            (account_id,),
        ).fetchone()
        if row is None:
            return None
        normalized, password, totp = row
        try:
            password_blob, totp_blob = bytes(password), bytes(totp)
        except TypeError:
            raise CredentialError("已保存的登录凭据无效，请重新导入该账号。") from None
        secret_password = unprotect(password_blob, normalized, "password")
        secret_totp = unprotect(totp_blob, normalized, "totp")
        if not secret_password:
            raise CredentialError("已保存的密码为空，请重新导入该账号。")
        try:
            normalize_totp(secret_totp)
        except ValueError:
            raise CredentialError("已保存的 2FA 密钥无效，请重新导入该账号。") from None
        return secret_password, secret_totp

    def edit(self, account_id: int, group: str, tags: str, note: str):
        with self.db:
            self.db.execute(
                "UPDATE account SET group_name=?,tags=?,note=? WHERE id=?",
                (group.strip(), tags.strip(), note.strip(), account_id),
            )

    def remove(self, ids: list[int]):
        with self.db:
            self.db.executemany("DELETE FROM account WHERE id=?", ((i,) for i in ids))

    def _set(
        self,
        server: str,
        a: Account,
        item: Credential | None,
        state: str,
        timestamp: str,
        authorized: bool = False,
    ):
        if item and email_key(item.email) != email_key(a.email):
            raise ValueError("账号邮箱与远程记录不一致")
        same = item is None or a.remote_id == item.id
        last = a.authorized_at if same else ""
        details = item.details if item else Details()
        # A credential listing can lag behind an explicit usage query.
        cached = a.details.quota
        if (
            item
            and same
            and not authorized
            and cached.fetched
            and (not item.plan or item.plan == a.plan)
            and (
                not details.quota.available
                or (cached.observed_at or 0) > (details.quota.observed_at or 0)
            )
        ):
            details = replace(details, quota=cached)
        self.db.execute(
            """
            INSERT OR REPLACE INTO binding
            (account_id,server,remote_id,state,plan,authorized_at,synced_at,details)
            VALUES(?,?,?,?,?,?,?,?)
        """,
            (
                a.id,
                server,
                item.id if item else a.remote_id,
                state,
                item.plan if item else "",
                timestamp if authorized else last,
                timestamp,
                details.dump(),
            ),
        )

    def sync(self, server: str, records: list[Credential]):
        groups = group_remote(records)
        stamp = now()
        with self.db:
            for a in self.accounts(server):
                item, state = match(groups.get(email_key(a.email), []), a.remote_id)
                self._set(server, a, item, state, stamp)

    def link(self, server: str, a: Account, item: Credential, *, authorized: bool = False):
        with self.db:
            self._set(server, a, item, item.state, now(), authorized)

    def save_quotas(self, server: str, results: list[tuple[Account, Credential]]):
        stamp = now()
        with self.db:
            for account, item in results:
                self._set(server, account, item, item.state, stamp)

    def event(self, server: str, a: Account, result: str, detail: str):
        with self.db:
            self.db.execute(
                "INSERT INTO event(account_id,server,time,result,detail) VALUES(?,?,?,?,?)",
                (a.id, server, now(), result, detail),
            )
            self.db.execute("DELETE FROM event WHERE id <= (SELECT max(id)-1000 FROM event)")

    def history(self, server: str) -> list[tuple[str, ...]]:
        return self.db.execute(
            """
            SELECT e.time,a.email,e.result,e.detail FROM event e JOIN account a ON a.id=e.account_id
            WHERE e.server=? ORDER BY e.id DESC LIMIT 1000
        """,
            (server,),
        ).fetchall()

    def preferences(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT name,value FROM preference"))

    def configure(self, **kwargs: str):
        allowed = {"server", "browser", "theme", "http_confirmed", "check_updates", "update_checked"}
        if not kwargs.keys() <= allowed:
            raise ValueError("未知设置")
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO preference(name,value) VALUES(?,?)", kwargs.items()
            )

    def close(self):
        self.db.close()
