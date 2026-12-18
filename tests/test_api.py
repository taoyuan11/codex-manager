import json
from urllib.parse import urlencode

import httpx
import pytest

from codex_manager.api import (
    CPA,
    CPAMP,
    REDIRECT,
    BlockingProblem,
    Outcome,
    Problem,
    check_login_url,
    cpamp_address,
    parse_credentials,
    server_address,
)

SERVER = "http://192.168.1.10:8317"
STATE = "fake_state-123"
LOGIN_URL = "https://auth.openai.com/oauth/authorize?" + urlencode(
    {
        "redirect_uri": REDIRECT,
        "state": STATE,
        "response_type": "code",
        "code_challenge_method": "S256",
        "code_challenge": "challenge",
        "client_id": "app_EMoamEEZ73f0CkXaXp7hrann",
    }
)


@pytest.mark.parametrize(
    "bad",
    [
        "http://8.8.8.8",
        "http://website.test",
        "ftp://site.test",
        "http://127.0.0.1@site.test",
        "http://192.168.1.2:abc/",
        "https://host/../x",
        "https://host?key=123",
        "http://host#fragment",
        "https://user:pwd@host",
        "http://",
    ],
)
def test_server_address_rejection(bad):
    with pytest.raises(Problem):
        server_address(bad)


@pytest.mark.parametrize(
    "url", [SERVER, "http://127.0.0.1:5000", "http://[::1]:111", "https://site.test/prefix"]
)
def test_server_address(url):
    assert server_address(url + "/v8/management/") == url
    assert server_address(url + "/management.html") == url


CONSOLE = "https://gateway.example.test/gateway/panel123"
BRIDGE = CONSOLE + "/api/v2/cpamp"


@pytest.mark.parametrize("suffix", ["", "/", "/ui/", "/api/v2", "/api/v2/cpamp/"])
def test_cpamp_address(suffix):
    assert cpamp_address(CONSOLE + suffix) == BRIDGE
    assert cpamp_address(BRIDGE) == BRIDGE


@pytest.mark.parametrize(
    "path",
    [
        "", "/", "/api/v2", "/api/v2/cpamp", "/.well-known/cpamp-bootstrap/ui",
        "/login#handoff=value", "/panel?key=secret", "/panel/v1", "/a//b", "/a/%2e%2e/b",
    ],
)
def test_cpamp_reject_ambiguous_address(path):
    with pytest.raises(Problem):
        cpamp_address("https://site.test" + path)


def test_cpamp_bridge_workflow():
    calls = []
    row = {
        "provider": "codex", "id": "one.json", "email": "a@example.test", "status": "active",
        "auth_index": "one", "id_token": {"chatgpt_account_id": "test-account"},
    }

    def handle(req):
        assert req.headers["Authorization"] == "Bearer local-test-admin"
        route = str(req.url).split("?")[0]
        assert route.startswith(BRIDGE + "/")
        step = (req.method, route.removeprefix(BRIDGE + "/"))
        calls.append(step)
        if step == ("GET", "v8/management/credentials"):
            return httpx.Response(200, json={"files": [row] if len(calls) > 1 else []})
        if step == ("GET", "v0/management/codex-auth-url"):
            assert not req.url.query
            return httpx.Response(200, json={"status": "ok", "url": LOGIN_URL, "state": STATE})
        if step == ("POST", "v0/management/oauth-callback"):
            assert json.loads(req.content) == {"provider": "codex", "code": "test-code", "state": STATE}
            assert not req.url.query
            return httpx.Response(200, json={"status": "ok"})
        if step == ("GET", "v0/management/get-auth-status"):
            assert req.url.params["state"] == STATE
            return httpx.Response(
                200, json={"status": "ok", "auth_id": "one.json", "saved": True, "adopted": True}
            )
        if step == ("DELETE", "v0/management/oauth-session"):
            assert req.url.params["state"] == STATE
            return httpx.Response(200, json={"status": "ok", "cancelled": True})
        assert step == ("POST", "v0/management/api-call")
        body = json.loads(req.content)
        assert body["auth_index"] == "one"
        assert body["header"]["Authorization"] == "Bearer $TOKEN$"
        assert body["header"]["ChatGPT-Account-Id"] == "test-account"
        assert b"local-test-admin" not in req.content
        usage = {"rate_limit": {"primary_window": {"used_percent": 20, "limit_window_seconds": 18000}}}
        return httpx.Response(200, json={"status_code": 200, "body": json.dumps(usage)})

    with CPA(BRIDGE, "local-test-admin", transport=httpx.MockTransport(handle)) as client:
        assert client.detect() == [] and client.version == CPAMP
        login = client.start("a@example.test", None)
        assert not login.guarded
        client.callback(login.state, "test-code")
        assert client.status(STATE) == Outcome("one.json", True)
        assert client.fetch_quota(client.list_credentials()[0]).details.quota.limits[0].remaining == 80
        assert client.cancel(client.start("a@example.test", None).state)
    assert len(calls) == 8


@pytest.mark.parametrize("status", [301, 401, 403, 404, 405, 429, 503])
def test_cpamp_does_not_fall_back_to_direct_cpa(status):
    calls = []

    def handle(req):
        calls.append(str(req.url))
        return httpx.Response(status, text="private", headers={"Location": "https://different.test/"})

    with CPA(BRIDGE, "test-admin", transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(BlockingProblem) as exc:
            client.detect()
        assert "private" not in str(exc.value)
    assert calls == [BRIDGE + "/v8/management/credentials"]


@pytest.mark.parametrize("result", [{}, {"auth_id": "old"}, {"saved": True}, {"saved": False}])
def test_cpamp_requires_positive_save_evidence(result):
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"status": "ok", **result}))
    with CPA(BRIDGE, "test-admin", transport=transport) as client, pytest.raises(Problem):
        client.status(STATE)


@pytest.mark.parametrize("change", ["host", "state", "redirect", "pkce", "client", "duplicate"])
def test_reject_different_authorization(change):
    check_login_url(LOGIN_URL, STATE)
    url = {
        "host": LOGIN_URL.replace("auth.openai.com", "auth.openai.com.site.test"),
        "state": LOGIN_URL.replace(STATE, "wrong"),
        "redirect": LOGIN_URL.replace("1455", "1456"),
        "pkce": LOGIN_URL.replace("S256", "plain"),
        "client": LOGIN_URL.replace("app_", "other_"),
        "duplicate": LOGIN_URL + "&state=" + STATE,
    }[change]
    with pytest.raises(Problem):
        check_login_url(url, STATE)


def test_parse_records():
    item = {
        "id": "a.json",
        "email": "A@site.test",
        "provider": "codex",
        "status": "active",
        "id_token": {"plan_type": "plus", "hidden": "secret"},
        "secret": "ignored",
    }
    records = parse_credentials(
        {
            "files": [
                item,
                dict(item, provider="xai"),
                dict(item, disabled=True),
                dict(item, requires_sign_in=True),
                dict(item, unavailable=True),
                dict(item, account_type="api_key"),
                dict(item, id_token="secret", status=None),
            ]
        }
    )
    assert [r.state for r in records] == ["linked", "disabled", "expired", "error", "unknown"]
    assert records[0].email == "a@site.test" and records[0].plan == "plus"
    assert "secret" not in repr(records)
    with pytest.raises(Problem):
        parse_credentials({})


@pytest.mark.parametrize("version", ["v8", "v0"])
def test_cpa_contract(version):
    seen = []

    def answer(request):
        route = request.url.path
        seen.append((request.method, route))
        if route.endswith(("/oauth/callback", "/oauth-callback")):
            assert "authorization" not in request.headers
            assert json.loads(request.content) == {
                "provider": "codex",
                "state": STATE,
                "code": "sample",
            }
            assert not request.url.query
            return httpx.Response(200, json={"status": "ok"})
        assert request.headers["authorization"] == "Bearer test-key"
        if version == "v0" and route.startswith("/v8/"):
            return httpx.Response(404)
        assert route.startswith(f"/{version}/management/")
        if route.endswith(("/credentials", "/auth-files")):
            return httpx.Response(
                200, json={"files": [{"name": "a.json", "email": "a@site.test", "type": "codex"}]}
            )
        if route.endswith(("/oauth/auth-url", "/codex-auth-url")):
            if version == "v8":
                assert request.method == "POST"
                assert json.loads(request.content) == {
                    "provider": "codex",
                    "expected_email": "a@site.test",
                    "name": "a.json",
                    "is_webui": False,
                }
            else:
                assert request.method == "GET"
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "state": STATE,
                    "url": LOGIN_URL,
                    "expected_email_enforced": version == "v8",
                },
            )
        assert request.url.params["state"] == STATE
        if request.method == "DELETE":
            return httpx.Response(200, json={"status": "ok", "cancelled": True})
        if route.endswith(("/oauth/status", "/get-auth-status")):
            return httpx.Response(200, json={"status": "ok", "auth_id": "a.json", "adopted": True})
        pytest.fail("unexpected request")

    with CPA(SERVER, "test-key", transport=httpx.MockTransport(answer)) as client:
        target = client.detect()[0]
        assert client.version == version
        login = client.start(target.email, target)
        assert login.guarded == (version == "v8")
        assert STATE not in repr(login)
        client.callback(login.state, "sample")
        assert client.status(login.state) == Outcome("a.json", True)
        assert client.cancel(login.state)
    assert seen[0] == ("GET", "/v8/management/credentials")
    assert len(seen) == (5 if version == "v8" else 6)


@pytest.mark.parametrize("status", [401, 403, 429, 500, 301])
def test_no_downgrade_no_secrets(status):
    calls = []

    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(
            status, text="upstream-private", headers={"Location": "https://different.test"}
        )

    with (
        CPA(SERVER, "private-key", transport=httpx.MockTransport(handler)) as api,
        pytest.raises(BlockingProblem) as err,
    ):
        api.detect()
    assert "private" not in str(err.value)
    assert calls == ["/v8/management/credentials"]


def test_outcomes():
    answers = iter(
        [
            {"status": "wait"},
            {"status": "ok", "saved": False},
            {"status": "error", "error": "codex_email_mismatch"},
            {"status": "error", "error": "upstream-private"},
        ]
    )
    with CPA(
        SERVER, "key", transport=httpx.MockTransport(lambda _: httpx.Response(200, json=next(answers)))
    ) as api:
        assert api.status(STATE) is None
        for expected in ("授权失败", "拒绝保存", "授权失败"):
            with pytest.raises(Problem, match=expected) as err:
                api.status(STATE)
            assert "private" not in str(err.value)
