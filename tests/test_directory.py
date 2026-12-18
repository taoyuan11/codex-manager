import sqlite3

import pytest

from codex_manager.dialogs import read_source
from codex_manager.directory import Credential, Directory, preview, totals


@pytest.mark.parametrize(("previous", "expected"), [("light", "system"), ("dark", "dark")])
def test_legacy_theme_migrates_only_once(tmp_path, previous, expected):
    path = tmp_path / "legacy.db"
    db = sqlite3.connect(path)
    with db:
        db.execute("CREATE TABLE preference(name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT INTO preference VALUES('theme', ?)", (previous,))
    db.close()
    d = Directory(path)
    assert d.preferences()["theme"] == expected
    d.configure(theme="light")
    d.close()
    reopened = Directory(path)
    assert reopened.preferences()["theme"] == "light"
    reopened.close()


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "gb18030"])
def test_import(tmp_path, encoding):
    path = tmp_path / "input.txt"
    path.write_text(
        " Person@site.test----local-test-pass----jbsw y3dp-ehpk3pxp\r\n"
        "person@site.test\n \nexisting@site.test\n"
        "错误行\nmissing@site.test----short\nsecond@site.test\n",
        encoding=encoding,
        newline="",
    )
    result = read_source(path, ["EXISTING@site.test"])
    assert result.emails == ["Person@site.test", "second@site.test"]
    assert result.duplicates == 2 and result.invalid == [5, 6]
    assert result.updates == {}
    assert result.logins["person@site.test"].password == "local-test-pass"
    assert result.logins["person@site.test"].totp == "JBSWY3DPEHPK3PXP"
    assert "local-test-pass" not in repr(result) and "JBSWY3DPEHPK3PXP" not in repr(result)
    target = tmp_path / "contacts.db"
    d = Directory(target)
    summary = d.import_accounts(result)
    assert (summary.added, summary.updated, summary.credentials) == (2, 0, 1)
    accounts = {a.email: a for a in d.accounts("https://example.test")}
    assert accounts["Person@site.test"].has_credentials
    assert not accounts["second@site.test"].has_credentials
    assert d.login_credentials(accounts["Person@site.test"].id) == (
        "local-test-pass",
        "JBSWY3DPEHPK3PXP",
    )
    assert d.login_credentials(accounts["second@site.test"].id) is None
    assert d.add(["person@site.test", "ignored-password----x----z@example.test"]) == 0
    with pytest.raises(ValueError):
        d.configure(key="ignored-secret")
    d.close()
    stored = target.read_bytes()
    assert b"local-test-pass" not in stored and b"JBSWY3DPEHPK3PXP" not in stored
    assert b"jbsw y3dp" not in stored.lower()


def test_import_updates_existing_credentials_and_remove_cascades(tmp_path):
    d = Directory(tmp_path / "update.db")
    d.add(["first@example.test"])
    result = preview(
        [
            "FIRST@example.test----first-pass----JBSWY3DPEHPK3PXP",
            "second@example.test----second-pass----GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
        ],
        ["first@example.test"],
    )
    assert result.emails == ["second@example.test"]
    assert result.updates.keys() == {"first@example.test"}
    summary = d.import_accounts(result)
    assert (summary.added, summary.updated, summary.credentials) == (1, 1, 2)
    accounts = {a.email: a for a in d.accounts("")}
    assert all(a.has_credentials for a in accounts.values())
    assert d.login_credentials(accounts["first@example.test"].id)[0] == "first-pass"

    # A plain email-only duplicate leaves the already stored credentials untouched.
    plain = preview(["first@example.test"], ["first@example.test", "second@example.test"])
    assert plain.duplicates == 1 and not plain.updates and not plain.emails
    unchanged = d.import_accounts(plain)
    assert (unchanged.added, unchanged.updated, unchanged.credentials) == (0, 0, 0)
    assert d.login_credentials(accounts["first@example.test"].id)[0] == "first-pass"

    replacement = preview(
        ["first@example.test----replacement-pass----GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"],
        ["first@example.test"],
    )
    updated = d.import_accounts(replacement)
    assert (updated.added, updated.updated, updated.credentials) == (0, 1, 1)
    assert d.login_credentials(accounts["first@example.test"].id) == (
        "replacement-pass",
        "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
    )
    d.remove([accounts["first@example.test"].id])
    assert not d.db.execute(
        "SELECT 1 FROM login_credential WHERE account_id=?",
        (accounts["first@example.test"].id,),
    ).fetchone()
    d.close()


def test_match_metadata_and_isolation(tmp_path):
    d = Directory(tmp_path / "contacts.db")
    d.add(["a@site.test", "b@site.test"], "west")
    s = "https://one.example.test"
    one = Credential("a@site.test", "1", "one", "pro", "linked")
    two = Credential("a@site.test", "2", "two", "free", "disabled")
    d.sync(s, [one, two])
    b, a = d.accounts(s)
    assert a.state == "choose" and not a.remote_id
    assert totals([a, b]) == (2, 0, 1, 1)
    with pytest.raises(ValueError):
        d.link(s, b, one)
    d.link(s, a, one, authorized=True)
    d.edit(a.id, "east", "demo", "notes")
    d.event(s, a, "完成", "ok")
    d.sync(s, [two, one])
    a = d.accounts(s)[1]
    assert (a.state, a.remote_id, a.group_name, a.tags, a.note) == (
        "linked",
        "1",
        "east",
        "demo",
        "notes",
    )
    assert a.authorized_at and a.synced_at
    d.sync(s, [two])
    assert d.accounts(s)[1].state == "choose"
    d.sync(s, [])
    assert d.accounts(s)[1].state == "unknown"
    assert d.accounts("https://two.example.test")[1].state == "new"
    assert len(d.history(s)) == 1 and not d.history("other")
    d.remove([a.id])
    assert [item.id for item in d.accounts(s)] == [b.id]
    assert d.history(s) == []
    assert not d.db.execute("SELECT * FROM binding WHERE account_id=?", (a.id,)).fetchall()
    d.close()


def test_separators():
    result = preview(["", "a@example.test----value----with----delimiters", "----x----y", "nobody"])
    assert not result.emails and not result.logins and not result.updates
    assert result.invalid == [2, 3, 4]


@pytest.mark.parametrize(
    "line",
    [
        "a@example.test----pass----not base32!",
        "a@example.test----pass----",
        "a@example.test--------JBSWY3DPEHPK3PXP",
        "a@example.test----pass----short",
        "a@example.test----pass----JBSWY3DPEHPK3PXP----extra",
    ],
)
def test_rejects_incomplete_or_malformed_login_credentials(line):
    result = preview([line])
    assert not result.emails and result.invalid == [1]
    assert not result.logins and not result.updates


def test_plain_email_can_be_enriched_later_without_duplicating_the_account():
    result = preview(
        ["person@example.test", "person@example.test----local-test-pass----JBSWY3DPEHPK3PXP"]
    )
    assert result.emails == ["person@example.test"]
    assert result.duplicates == 1
    assert result.logins["person@example.test"].password == "local-test-pass"
