"""Server mode fails closed: the reader is believed only from the sign-in
proxy's address, and without that address configured nothing is served."""

import importlib
import pathlib

import pytest
from fastapi.routing import APIRoute

from lastread import cli
from lastread.server import proxy
from tests import ELSEWHERE, PROXY, client_at
from tests.test_web import client

FORGED = {"Remote-User": "robin", "Remote-Email": "robin@example.org", "X-Forwarded-For": PROXY[0], "X-Real-IP": PROXY[0]}
NOT_THROUGH = "This page is only served through its sign-in proxy."


def test_every_place_that_says_which_header_is_believed_names_both():
    """The server knows a reader by Remote-User or Remote-Email. An admin who is told to guard only
    the first leaves the second to whoever's browser sends it."""
    root = pathlib.Path(__file__).resolve().parents[1]
    for page in ("README.md", "docs/how-it-works.md", "examples/docker-compose.example.yml"):
        text = (root / page).read_text()
        assert "Remote-User" in text and "Remote-Email" in text, page
    assert "Remote-User and Remote-Email" in proxy.HOW


def test_parse_and_trusted():
    nets = proxy.parse(" 192.0.2.10, 10.1.0.0/16 ;2001:db8::/32,, ")
    assert [str(n) for n in nets] == ["192.0.2.10/32", "10.1.0.0/16", "2001:db8::/32"]
    for host, yes in (
        ("192.0.2.10", True),
        ("192.0.2.11", False),
        ("10.1.200.3", True),
        ("10.2.0.1", False),
        ("2001:db8::7", True),
        ("2001:db9::7", False),
        ("::ffff:192.0.2.10", True),
        ("testclient", False),
        ("", False),
        (None, False),
    ):
        assert proxy.trusted(host, nets) is yes, host
    assert proxy.parse("") == [] and proxy.parse(None) == [] and not proxy.trusted("192.0.2.10", [])
    with pytest.raises(proxy.BadSetting, match="'the-proxy' is not an address"):
        proxy.parse("192.0.2.10, the-proxy")


def test_a_forged_login_from_anywhere_but_the_proxy_gets_403_on_every_route(tmp_path, monkeypatch):
    through = client(tmp_path, monkeypatch)
    import lastread.web.app as web

    outside = client_at(web.app, ELSEWHERE)
    checked, left_open = [], set()
    for route in web.app.routes:
        if not isinstance(route, APIRoute):
            continue
        path = route.path.replace("{content_id:path}", "old").replace("{reader}", "robin")
        assert "{" not in path, path
        if path in web.OPEN_PATHS or path.startswith(web.OPEN_PREFIXES):
            left_open.add(route.path)
            continue
        for method in route.methods - {"HEAD", "OPTIONS"}:
            r = outside.request(method, path, headers=FORGED, data={"x": "1"}, follow_redirects=False)
            assert (r.status_code, r.text) == (403, NOT_THROUGH), (method, path, r.status_code)
            checked.append((method, path))
    # Every page and every form was refused; exactly these routes are open (each with a key of its own, or no data).
    app = {"/api/app/books", "/api/app/book", "/api/app/books/sync", "/api/app/live", "/api/app/cover"}
    assert left_open == {"/healthz", "/upload", "/collection", "/api/stats/{reader}"} | app
    assert {
        ("GET", "/"),
        ("GET", "/settings"),
        ("GET", "/admin"),
        ("POST", "/sync"),
        ("POST", "/mode"),
        ("POST", "/signup"),
        ("POST", "/settings/token"),
        ("POST", "/admin/remove"),
        ("GET", "/cover/old"),
        ("GET", "/details/old"),
        ("POST", "/settings/stats/token"),
    } <= set(checked)
    # The same login through the proxy is served: the refusal is about the address, nothing else.
    assert through.get("/", headers={"Remote-User": "robin"}).status_code == 200
    assert outside.get("/", headers={"Remote-User": "robin"}).status_code == 403
    assert outside.get("/").status_code == 403  # also without a forged header


def test_a_change_sent_by_another_site_is_refused_on_every_route(tmp_path, monkeypatch):
    """Another site can have the browser of someone who is signed in send a form
    here. No route has to think of that itself: also not one made later."""
    c = client(tmp_path, monkeypatch)
    import lastread.web.app as web

    @web.app.post("/a-form-of-later")
    def a_form_of_later():
        return "done"

    with_a_key = set()
    for route in web.app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in route.methods - {"GET", "HEAD", "OPTIONS"}:
            for sent in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Referer": "https://evil.example/kobo.example.org"}):
                r = c.request(method, route.path, headers={"Remote-User": "robin", **sent}, follow_redirects=False)
                if r.status_code == 401:
                    with_a_key.add((method, route.path))
                else:
                    assert (r.status_code, r.text) == (403, "cross-origin form refused"), (method, route.path, sent)
    # These want a token that no browser sends along by itself, and come from a program, without an Origin.
    assert with_a_key == {("PUT", "/upload"), ("POST", "/api/app/book"), ("POST", "/api/app/books/sync"), ("POST", "/api/app/live")}
    # From the page itself it is done, and a link from another site still opens the page.
    h = {"Remote-User": "robin"}
    assert c.post("/a-form-of-later", headers=h | {"Origin": "https://kobo.example.org"}).json() == "done"
    assert c.get("/", headers=h | {"Referer": "https://evil.example/"}).status_code == 200


def test_what_anyone_may_reach_gives_nothing_away(tmp_path, monkeypatch):
    client(tmp_path, monkeypatch)
    import lastread.web.app as web

    outside = client_at(web.app, ELSEWHERE)
    assert outside.get("/healthz").text == "ok"
    assert outside.get("/static/kobo.css").status_code == 200
    # The paths with a token of their own still want it, forged login or not.
    assert outside.put("/upload", headers=FORGED, content=b"x").status_code == 401
    assert outside.get("/collection", headers=FORGED).status_code == 401
    assert outside.get("/api/stats/robin", headers=FORGED).status_code == 401
    for method, path in (("GET", "/api/app/books"), ("POST", "/api/app/book"), ("POST", "/api/app/books/sync"), ("POST", "/api/app/live")):
        r = outside.request(method, path, headers=FORGED, json={"id": "old", "sync": "on", "live": True})
        assert (r.status_code, r.json()) == (401, {"error": "missing bearer token"}), (method, path)
    assert outside.get("/api/app/cover?id=old", headers=FORGED | {"Authorization": "Bearer nonsense"}).status_code == 401


def test_without_a_proxy_address_nothing_is_served_and_the_server_does_not_start(tmp_path, monkeypatch, capsys):
    c = client(tmp_path, monkeypatch)
    monkeypatch.delenv("KHS_TRUSTED_PROXIES")
    import lastread.web.app as web

    importlib.reload(web)
    for address in (PROXY, ELSEWHERE, ("127.0.0.1", 1)):
        nobody = client_at(web.app, address)
        assert nobody.get("/", headers={"Remote-User": "robin"}).status_code == 403
        assert nobody.get("/healthz").status_code == 200
    with pytest.raises(RuntimeError, match="Set KHS_TRUSTED_PROXIES"), client_at(web.app):
        pass  # the app refuses to start
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: pytest.fail("the server was started"))
    for value in (None, "", "the-proxy"):
        if value is None:
            monkeypatch.delenv("KHS_TRUSTED_PROXIES", raising=False)
        else:
            monkeypatch.setenv("KHS_TRUSTED_PROXIES", value)
        with pytest.raises(SystemExit) as ex:
            cli.main(["serve"])
        assert "not started" in str(ex.value.code) and "KHS_TRUSTED_PROXIES" in str(ex.value.code)
    assert c is not None


def test_the_server_keeps_no_access_log(monkeypatch):
    """A request's path and query hold what a reader looked at: a file's name, the words of a search."""
    import uvicorn

    started = {}
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: started.update(kw))
    monkeypatch.setenv("KHS_TRUSTED_PROXIES", PROXY[0])
    cli.main(["serve"])
    assert started["access_log"] is False and started["proxy_headers"] is False
