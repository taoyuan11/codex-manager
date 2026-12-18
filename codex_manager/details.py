"""Normalized, non-secret metadata from CPA and Codex usage responses."""

import json
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime


def _number(value, maximum: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        n = float(value)
    except (ValueError, OverflowError):
        return None
    return n if math.isfinite(n) and 0 <= n <= maximum else None


def _integer(value, maximum=10**15) -> int | None:
    n = _number(value, maximum)
    return int(n) if n is not None and n.is_integer() else None


def timestamp(value) -> int | None:
    seconds = _number(value, 10**13)
    if seconds is not None:
        if seconds > 10**11:
            seconds /= 1000  # Milliseconds since epoch.
    elif isinstance(value, str):
        try:
            seconds = datetime.fromisoformat(value.strip()).timestamp()
        except (ValueError, OSError, OverflowError):
            return None
    else:
        return None
    return int(seconds) if 1 <= seconds < 10**10 else None


def local_time(stamp: int | None) -> str:
    if not stamp:
        return ""
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M:%S")


def mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def plan_name(*values) -> str:
    for value in values:
        if isinstance(value, str) and re.fullmatch(r"[\w -]{1,32}", value.strip()):
            return value.strip()
    return ""


@dataclass(frozen=True)
class Limit:
    kind: str
    minutes: int | None
    used_percent: float | None
    reset_at: int | None

    @property
    def title(self) -> str:
        if self.kind == "review":
            return "代码审查"
        if self.minutes == 10080:
            return "每周"
        if self.minutes:
            if self.minutes % 1440 == 0:
                return f"{self.minutes // 1440} 天"
            if self.minutes % 60 == 0:
                return f"{self.minutes // 60} 小时"
            return f"{self.minutes} 分钟"
        return "主额度" if self.kind == "primary" else "次额度"

    @property
    def remaining(self) -> float | None:
        return None if self.used_percent is None else 100 - self.used_percent

    def stale(self, now: int) -> bool:
        return self.reset_at is not None and self.reset_at <= now

    def display(self, now: int) -> str:
        if self.stale(now):
            return "待刷新"
        if self.remaining is None:
            return "—"
        if 0 < self.remaining < 0.1:
            return "<0.1%"
        return f"{round(self.remaining, 1):g}%"


@dataclass(frozen=True)
class Quota:
    limits: tuple[Limit, ...] = ()
    credits: str = ""
    observed_at: int | None = None
    fetched: bool = False
    reached: bool = False

    @property
    def available(self):
        return bool(self.limits or self.credits or self.reached)


@dataclass(frozen=True)
class Details:
    subscription_start: int | None = None
    subscription_until: int | None = None
    token_expires_at: int | None = None
    last_refresh: int | None = None
    next_retry: int | None = None
    success: int | None = None
    failed: int | None = None
    quota_blocked: bool = False
    quota: Quota = field(default_factory=Quota)

    def dump(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":")) if self != Details() else "{}"

    @classmethod
    def load(cls, raw: str | None):
        if not raw or raw == "{}":
            return cls()
        try:
            fields = json.loads(raw)
            quota = fields.pop("quota", {})
            limits = tuple(Limit(**v) for v in quota.pop("limits", []))
            return cls(**fields, quota=Quota(**quota, limits=limits))
        except (ValueError, TypeError, AttributeError):
            return cls()


def _credit_balance(unlimited, balance) -> str:
    if str(unlimited).lower() == "true":
        return "不限"
    number = _number(balance, 10**12)
    if number is None:
        return ""
    return f"{number:.6f}".rstrip("0").rstrip(".")


def _limit(kind, data, observed_at):
    minutes = _integer(data.get("window_minutes"), 525600)
    seconds = _integer(data.get("limit_window_seconds"), 31536000)
    if seconds and seconds % 60 == 0:
        minutes = seconds // 60
    used = _number(data.get("used_percent"), 100)
    reset = timestamp(data.get("reset_at"))
    after = _integer(data.get("reset_after_seconds"), 31536000)
    if not reset and observed_at and after is not None:
        reset = observed_at + after
    if used is None and reset is None:
        return None
    return Limit(kind, minutes, used, reset)


def parse_quota(data: dict, fetched_at: int | None = None) -> Quota:
    """Read a single observation. A primary window may itself be weekly."""
    observed_at = fetched_at or timestamp(data.get("observed_at"))
    headers = {k.lower(): v for k, v in mapping(data.get("signals")).items()}
    rate = mapping(data.get("rate_limit"))
    review = mapping(data.get("code_review_rate_limit"))
    limits = []
    for kind, prefix, window in (
        ("primary", "x-codex-primary-", rate.get("primary_window")),
        ("secondary", "x-codex-secondary-", rate.get("secondary_window")),
        ("review", "x-codex-code-review-primary-", review.get("primary_window")),
    ):
        fields = {
            k[len(prefix) :].replace("-", "_"): v for k, v in headers.items() if k.startswith(prefix)
        }
        limit = _limit(kind, mapping(window) or fields, observed_at)
        if limit:
            limits.append(limit)
    credits = mapping(data.get("credits"))
    balance = _credit_balance(
        credits.get("unlimited", headers.get("x-codex-credits-unlimited")),
        credits.get("balance", headers.get("x-codex-credits-balance")),
    )
    reached = rate.get("limit_reached", headers.get("x-codex-limit-reached"))
    return Quota(tuple(limits), balance, observed_at, bool(fetched_at), str(reached).lower() == "true")


def parse_details(entry: dict, claims: dict) -> Details:
    return Details(
        subscription_start=timestamp(claims.get("chatgpt_subscription_active_start")),
        subscription_until=timestamp(claims.get("chatgpt_subscription_active_until")),
        token_expires_at=timestamp(entry.get("access_token_expires_at")),
        last_refresh=timestamp(entry.get("last_refresh")),
        next_retry=timestamp(entry.get("next_retry_after")),
        success=_integer(entry.get("success")),
        failed=_integer(entry.get("failed")),
        quota_blocked=entry.get("quota_blocked") is True,
        quota=parse_quota(mapping(entry.get("quota"))),
    )
