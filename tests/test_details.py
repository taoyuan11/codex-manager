"""Synthetic CPA account metadata, usage and database upgrades."""

import json
import sqlite3
from dataclasses import replace
from datetime import datetime

import httpx
import pytest

from codex_manager.api import CPA, Problem, QuotaProblem, parse_credentials
from codex_manager.details import Details, local_time, parse_quota, timestamp
from codex_manager.directory import Account, Directory
from codex_manager.tasks import Task

SERVER = "https://cpa.example.test/prefix"
OBSERVED = 1900000000


def record(**changes):
    data = {
        "email": "alice@example.test",
        "id": "one.json",
        "auth_index": "test-index",
        "provider": "codex",
        "status": "active",
        "id_token": {
            "plan_type": "plus",
            "chatgpt_account_id": "test-account",
            "chatgpt_subscription_active_start": "2030-01-02T08:00:00+08:00",
            "chatgpt_subscription_active_until": "2030-02-02T00:00:00Z",
            "hidden": "private-claims",
        },
        "access_token_expires_at": "2030-01-12T00:00:00Z",
        "last_refresh": "2030-01-01T00:00:00Z",
        "next_retry_after": 1900000000000,
        "success": 119,
        "failed": 0,
        "quota": {
            "observed_at": OBSERVED,
            "signals": {
                "X-Codex-Primary-Used-Percent": "24.5",
                "X-Codex-Primary-Window-Minutes": "300",
                "X-Codex-Primary-Reset-After-Seconds": "3600",
                "x-codex-secondary-used-percent": "100",
                "x-codex-secondary-window-minutes": "10080",
                "x-codex-secondary-reset-at": str(OBSERVED + 86400),
                "X-Codex-Credits-Balance": "123.40",
                "Authorization": "private-header",
            },
        },
        "refresh_error": {"message": "private-error"},
        "access_token": "private-token",
    }
    return parse_credentials({"files": [dict(data, **changes)]})[0]


def test_credentials_and_timezones():
    row = record()
    d = row.details
    assert d.subscription_start == timestamp("2030-01-02T00:00:00.000000Z")
    assert d.subscription_until == timestamp("2030-02-02T00:00:00Z")
    assert d.token_expires_at == timestamp("2030-01-12T00:00:00Z")
    assert local_time(d.subscription_until) == datetime.fromisoformat(
        "2030-02-02T00:00:00Z"
    ).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    assert (d.success, d.failed, d.next_retry) == (119, 0, OBSERVED)
    assert d.quota.credits == "123.4"
    first, second = d.quota.limits
    assert first.title == "5 小时" and first.display(OBSERVED) == "75.5%"
    assert first.reset_at == OBSERVED + 3600
    assert second.title == "每周" and second.display(OBSERVED) == "0%"
    assert second.display(OBSERVED + 86400) == "待刷新"
    assert d == Details.load(d.dump())
    for value in ["private-", "test-index", "test-account"]:
        assert value not in d.dump() and value not in repr(row)


@pytest.mark.parametrize("bad", [None, False, -1, float("nan"), "nan", "inf", {}, [], "private"])
def test_bad_data_does_not_show_false_quota_or_expiration(bad):
    row = record(
        quota={
            "observed_at": bad,
            "signals": {
                "x-codex-primary-used-percent": bad,
                "x-codex-primary-reset-at": bad,
                "x-codex-secondary-used-percent": 101,
                "x-codex-credits-balance": bad,
            },
        },
        id_token={"chatgpt_subscription_active_until": bad},
        success=bad,
    )
    assert not row.details.quota.available
    assert row.details.subscription_until is None and row.details.token_expires_at
    assert row.details.success is None


def test_free_weekly_and_review_limits():
    quota = parse_quota(
        {
            "rate_limit": {
                "primary_window": {"limit_window_seconds": 604800, "used_percent": 0},
                "secondary_window": None,
            },
            "code_review_rate_limit": {"primary_window": {"used_percent": 27}},
            "credits": {"unlimited": True},
        },
        OBSERVED,
    )
    assert [(lim.title, lim.remaining) for lim in quota.limits] == [("每周", 100), ("代码审查", 73)]
    assert quota.credits == "不限" and quota.fetched
    assert parse_quota({"signals": {"X-Codex-Limit-Reached": "true"}}).reached
    assert parse_quota({"credits": {"balance": 0}}).credits == "0"


@pytest.mark.parametrize("version,route", [("v8", "requests/api-call"), ("v0", "api-call")])
def test_quota_lookup_via_cpa(version, route):
    def answer(req):
        assert req.method == "POST" and str(req.url) == f"{SERVER}/{version}/management/{route}"
        data = json.loads(req.content)
        assert data["auth_index"] == "test-index"
        assert data["method"] == "GET" and data["url"] == "https://chatgpt.com/backend-api/wham/usage"
        assert data["header"]["ChatGPT-Account-Id"] == "test-account"
        assert data["header"]["Authorization"] == "Bearer $TOKEN$"
        assert b"test-management" not in req.content
        usage = {
            "email": "ALICE@example.test",
            "account_id": "test-account",
            "plan_type": "pro",
            "rate_limit": {"primary_window": {"used_percent": 30, "limit_window_seconds": 18000}},
            "credits": {"balance": "4.9"},
            "unknown": "private-data",
        }
        body = json.dumps(usage) if version == "v8" else usage
        return httpx.Response(200, json={"status_code": 200, "body": body})

    with CPA(SERVER, "test-management", transport=httpx.MockTransport(answer)) as client:
        client.version = version
        updated = client.fetch_quota(record())
    assert updated.plan == "pro" and updated.details.subscription_until
    assert updated.details.quota.fetched and updated.details.quota.credits == "4.9"
    assert updated.details.quota.limits[0].remaining == 70
    assert "private-data" not in repr(updated)


@pytest.mark.parametrize(
    "status,body",
    [
        (401, "private-error"),
        (500, "private-error"),
        (200, "bad-response"),
        (200, {}),
        (200, {"email": "wrong@example.test", "credits": {"balance": 10}}),
        (200, {"account_id": "different", "credits": {"balance": 10}}),
    ],
)
def test_usage_failures_are_sanitized(status, body):
    def answer(_):
        return httpx.Response(200, json={"status_code": status, "body": body})

    with CPA(SERVER, "key", transport=httpx.MockTransport(answer)) as client:
        with pytest.raises(QuotaProblem) as error:
            client.fetch_quota(record())
        assert "private" not in str(error.value) and "wrong" not in str(error.value)


def test_lookup_without_valid_identifier_is_skipped():
    with CPA(
        SERVER, "key", transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request"))
    ) as client:
        for row in [
            record(auth_index=""),
            record(id_token="private"),
            record(auth_index="invalid\nindex"),
        ]:
            with pytest.raises(QuotaProblem):
                client.fetch_quota(row)


def test_migrate_binding_keep_newest_usage_and_clear_on_relink(tmp_path):
    path = tmp_path / "upgrade.db"
    db = Directory(path)
    row = record()
    db.add([row.email], "Design")
    db.link(SERVER, db.accounts(SERVER)[0], row, authorized=True)
    db.close()
    with sqlite3.connect(path) as old:
        old.execute("ALTER TABLE binding DROP COLUMN details")
    old.close()
    db = Directory(path)
    a = db.accounts(SERVER)[0]
    assert (
        a.group_name == "Design"
        and a.authorized_at
        and a.remote_id == row.id
        and a.details == Details()
    )
    latest = parse_quota({"credits": {"balance": 41}}, OBSERVED + 1)
    db.save_quotas(SERVER, [(a, replace(row, details=replace(row.details, quota=latest)))])
    db.sync(SERVER, [row])
    db.close()
    db = Directory(path)
    assert db.accounts(SERVER)[0].details.quota == latest
    assert db.accounts("different")[0].details == Details()
    newer = replace(row.details.quota, observed_at=OBSERVED + 2)
    db.sync(SERVER, [replace(row, details=replace(row.details, quota=newer))])
    assert db.accounts(SERVER)[0].details.quota == newer
    db.sync(SERVER, [record(id="two.json")])
    assert db.accounts(SERVER)[0].details == Details()
    db.link(SERVER, a, record(id="two.json", quota=None))
    assert not db.accounts(SERVER)[0].details.quota.available
    db.close()
    for value in [b"private-", b"test-index", b"test-account"]:
        assert value not in path.read_bytes()


def test_batch_preserves_completed_queries_and_skips_unmatched():
    rows = [record(id=str(i), email=f"user{i}@example.test") for i in range(7)]
    targets = [Account(i, r.email, "", "", "", "", "new", "", "", "") for i, r in enumerate(rows)]
    seen = []

    class Client:
        version = "v8"

        def detect(self):
            return [
                *rows[1:3],
                replace(rows[1], id="other"),
                replace(rows[3], state="disabled"),
                *rows[4:],
            ]

        def fetch_quota(self, row):
            seen.append(row.id)
            if row.id == "2":
                raise QuotaProblem("未获取到可识别的额度数据。")
            if row.id == "5":
                raise Problem("CPA 请求超时。")
            return row

    task = Task("quota", SERVER, "test", "Edge")
    task.targets = targets
    task.query_quotas(Client())
    assert seen == ["2", "4", "5"]
    assert task.result == [(targets[4], rows[4])] and "超时" in task.quota_issue
    task.cancelled.set()
    task.query_quotas(Client())
    assert task.was_cancelled and not task.result and seen == ["2", "4", "5"]
