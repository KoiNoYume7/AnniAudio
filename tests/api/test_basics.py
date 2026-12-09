def test_health(api, sandbox):
    h = api.get("/api/health").json()
    assert h["ok"] is True
    assert h["version"]
    assert h["pid"] == sandbox.proc.pid
    assert h["uptimeSec"] >= 0
    assert h["autosavePath"].endswith("sandbox.json")
    assert h["logFile"].endswith("mixer.log")


def test_state_shape(api):
    s = api.get("/api/state").json()
    assert set(s) >= {"running", "controlPort", "inputs", "groups", "outputs"}


def test_endpoints_have_names_and_flags(api):
    eps = api.get("/api/endpoints").json()["endpoints"]
    assert eps
    for e in eps:
        assert e["name"] and isinstance(e["isRender"], bool) and isinstance(e["isDefault"], bool)
    assert any(e["isRender"] and e["isDefault"] for e in eps)


def test_endpoint_names_are_clean_utf8(api):
    # Device names with non-ASCII characters (e.g. the (R) sign) must not be double-encoded.
    for e in api.get("/api/endpoints").json()["endpoints"]:
        assert "Â" not in e["name"], e["name"]


def test_applications(api):
    apps = api.get("/api/applications").json()["applications"]
    assert isinstance(apps, list)
    pids = [a["processId"] for a in apps]
    assert len(pids) == len(set(pids)), "one entry per process"
    for a in apps:
        assert {"name", "displayName", "windowTitle", "endpoint", "isInput",
                "isActive", "isMuted", "volume", "isSystem"} <= set(a)


def test_unknown_route_404(api):
    assert api.get("/api/nope").status_code == 404


def test_cors_preflight(api):
    r = api.options("/api/groups")
    assert r.status_code == 204
    assert r.headers["access-control-allow-origin"] == "*"


def test_bad_route_ids(api):
    assert api.patch("/api/groups/abc", json={}).status_code == 404  # regex route doesn't match
    assert api.patch("/api/groups/99999999999999999999", json={"volume": 1}).status_code == 400
