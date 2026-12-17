import base64
import hashlib
import importlib
import json
import re

from lastread.engine import kobo_db, state
from lastread.server import accounts
from tests import client_at
from tests.test_core import MINE, OLD, make_kobo, matched


def client(tmp_path, monkeypatch):
    (tmp_path / "readers.yaml").write_text("readers:\n  robin:\n    identities: [robin, robin@example.org]\n")
    monkeypatch.setenv("KHS_DATA", str(tmp_path))
    monkeypatch.setenv("KHS_CONFIG", str(tmp_path / "readers.yaml"))
    monkeypatch.setenv("KHS_HOST", "kobo.example.org")
    import lastread.web.app as web

    importlib.reload(web)
    k = tmp_path / "k.sqlite"
    make_kobo(k, [OLD, MINE], [])
    st = state.connect(str(tmp_path / "state.db"))
    state.import_books(st, "robin", "kobo1", kobo_db.read_books(kobo_db.open_db(str(k))))
    matched(st, "old", "mine")
    return client_at(web.app)


def test_no_identity_gets_403(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    assert c.get("/").status_code == 403
    for path in ("/settings", "/admin", "/details/old", "/cover/old"):
        assert c.get(path).status_code == 403, path


def test_page_lists_books_for_mapped_user(tmp_path, monkeypatch):
    r = client(tmp_path, monkeypatch).get("/", headers={"Remote-Email": "Robin@example.org"})
    assert r.status_code == 200 and "Old Finished" in r.text and "Not connected to Hardcover yet" in r.text


def test_a_reader_is_not_taken_for_another_by_an_address_sent_along(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    assert "Old Finished" in c.get("/", headers={"Remote-User": "robin"}).text  # robin's books, and robin is there
    accounts.sign_up(state.connect(str(tmp_path / "state.db")), "sam", "sam@example.org")
    # Sam, signed in at the proxy as sam, with robin's address in a header the proxy let through.
    for forged in ("robin@example.org", "robin"):
        r = c.get("/", headers={"Remote-User": "sam", "Remote-Email": forged})
        assert r.status_code == 200 and "Old Finished" not in r.text, forged
        assert c.get("/details/old", headers={"Remote-User": "sam", "Remote-Email": forged}).status_code == 404
    # The address still finds a reader whose name at the proxy is no reader's: renamed there, or never sent.
    assert "Old Finished" in c.get("/", headers={"Remote-User": "robin-renamed", "Remote-Email": "robin@example.org"}).text


def test_one_readers_trouble_does_not_keep_the_hourly_sync_from_the_others(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    c.get("/", headers={"Remote-User": "robin"})
    st = state.connect(str(tmp_path / "state.db"))
    accounts.sign_up(st, "sam", "sam@example.org")
    st.execute("update reader set hardcover_live=1")
    st.commit()
    import lastread.web.app as web

    ran = []

    def run(db_path, reader, live, token=""):
        ran.append(reader)
        if reader == "robin":
            raise RuntimeError("database is locked")

    monkeypatch.setattr(web, "token_to_use", lambda con, reader, live: "a token")
    monkeypatch.setattr(web.job, "run", run)
    assert web.sync_every_reader() == 1 and ran == ["robin", "sam"]


def test_a_book_whose_id_holds_a_comma_is_switched_from_its_row(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin", "Origin": "https://kobo.example.org"}
    c.get("/", headers=h)
    cid = "file:///mnt/onboard/Pratchett, Terry/Mort.epub"  # as Calibre names its folders
    st = state.connect(str(tmp_path / "state.db"))
    k = tmp_path / "more.sqlite"
    make_kobo(k, [OLD, MINE, (cid, "Mort", "Terry Pratchett", "", 12, 1, "2026-09-29T10:00:00Z", 900)], [])
    state.import_books(st, "robin", "kobo1", kobo_db.read_books(kobo_db.open_db(str(k))))
    r = c.post("/mode", data={"ids": cid, "mode": "on"}, headers={**h, "X-Requested-With": "fetch"})
    assert r.status_code == 200 and r.json()["syncs"] is True
    assert st.execute("select mode from book where content_id=?", (cid,)).fetchone()[0] == "on"
    # Without JavaScript too; and several ids in one field still mean several books.
    c.post("/mode", data={"ids": cid, "mode": "off"}, headers=h, follow_redirects=False)
    assert st.execute("select mode from book where content_id=?", (cid,)).fetchone()[0] == "off"
    c.post("/mode", data={"ids": "old,mine", "mode": "on"}, headers=h, follow_redirects=False)
    assert [m for (m,) in st.execute("select mode from book where content_id in ('old', 'mine')")] == ["on", "on"]


def test_mode_post_and_cross_origin_refusal(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin"}
    bad = c.post("/mode", data={"ids": "old", "mode": "on"}, headers={**h, "Origin": "https://evil.example"})
    assert bad.status_code == 403
    ok = c.post("/mode", data={"ids": "old", "mode": "on"}, headers={**h, "Origin": "https://kobo.example.org"}, follow_redirects=False)
    assert ok.status_code == 303
    assert "mark Read, finished 2021-05-01" in c.get("/", headers=h).text


def card_of(page: str) -> str:
    at = page.index('<section class="firstrun" id="start"')
    return page[at : page.index("</section>", at)]


def test_getting_started_says_the_four_steps_until_the_reader_goes_live(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("KHS_SECRET_KEY", Fernet.generate_key().decode())  # a token can be kept: the step connects right there
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin"}
    page = c.get("/", headers=h).text
    card = card_of(page)
    assert '<h3 id="gs-h">Getting started</h3>' in card and card.count("<li") == 4
    # 1: not connected yet, so it is the step of now, with the sign-in as its one control; it comes back to the books.
    assert '<li class="here" aria-current="step"><span class="n">1</span><b>Connect to Hardcover</b>' in card
    assert (
        '<form method="post" action="/settings/connect"><input type="hidden" name="back" value="/">'
        '<button class="solid">Connect to Hardcover</button></form>' in card
    )
    assert "/settings#hardcover" not in card  # never sent to Settings for it
    # 2: done, the Kobo sent its books. 3: later, with the tally. 4: Go live, waiting for the connection.
    assert '<b>Plug in your Kobo</b><span class="s">2 books from your Kobo.</span>' in card
    assert "Books read before Lastread started begin as Off" in card
    assert '<button class="primary" disabled>Go live</button><span class="hint">Connect to Hardcover first.</span>' in card
    assert '<p class="intro">' not in page  # the line under Books would say the same
    before = int(re.search(r'<span class="count"><b>(\d+)</b>', card).group(1))
    # Switching a book on counts at once, for the row redrawn in place.
    d = c.post(
        "/mode", data={"ids": "old", "mode": "on"}, headers={**h, "X-Requested-With": "fetch", "Origin": "https://kobo.example.org"}
    ).json()
    assert d["on"] == before + 1
    # Connected: Go live is the step of now, with its question, and it comes back to the books.
    st = state.connect(str(tmp_path / "state.db"))
    accounts.set_token(st, "robin", "hc-token", "robin_reads")
    card = card_of(c.get("/", headers=h).text)
    assert card.count('<li class="done">') == 3 and '<span class="n">4</span><b>Go live</b>' in card
    assert (
        '<form method="post" action="/settings/live" data-confirm="Go live? From the next sync Lastread writes to your Hardcover shelf.">'
        '<input type="hidden" name="back" value="/"><input type="hidden" name="live" value="1"><button class="primary">Go live</button></form>'
        in card
    )
    went = c.post(
        "/settings/live",
        data={"live": "1", "back": "/", "confirmed": "1"},
        headers={**h, "Origin": "https://kobo.example.org"},
        follow_redirects=False,
    )
    assert went.status_code == 303 and went.headers["location"] == "/"
    # Going live is the last step, so Getting started is over.
    assert 'id="start"' not in c.get("/", headers=h).text
    # From Settings, the same form still goes back to Settings.
    back = c.post("/settings/live", data={"live": "0"}, headers={**h, "Origin": "https://kobo.example.org"}, follow_redirects=False)
    assert back.headers["location"] == "/settings?ok=dry"


def test_getting_started_on_a_server_adds_the_first_computer_in_its_step(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    o = {"Origin": "https://kobo.example.org"}
    st = state.connect(str(tmp_path / "state.db"))
    accounts.sign_up(st, "kim", "", "")
    kim = {"Remote-User": "kim"}
    page = c.get("/", headers=kim).text
    # No books: the card alone, no list, no legend.
    assert '<div class="sheet alone"><section class="firstrun" id="start"' in page and "<table" not in page and 'class="legend"' not in page
    card = card_of(page)
    assert "Tokens cannot be stored yet" in card  # this server has no key: the step says so instead of a button that would fail
    assert "On the computer you plug the Kobo into, the Lastread app sends your books here." in card
    assert '<li class="wide"><span class="n">2</span><b>Plug in your Kobo</b>' in card  # later: connecting comes first
    assert 'action="/settings/devices/add"' in card  # but the computer can be added already: the two do not wait for each other
    monkeypatch.setattr(accounts, "has_token", lambda con, name: True)  # connected
    card = card_of(c.get("/", headers=kim).text)
    assert '<li class="here wide" aria-current="step"><span class="n">2</span><b>Plug in your Kobo</b>' in card
    assert '<input type="text" id="gs-device" name="device" maxlength="40" value="kobo-kim" required>' in card
    assert 'action="/settings/devices/add" class="field adddev"><input type="hidden" name="back" value="/">' in card
    added = c.post(
        "/settings/devices/add", data={"device": "kobo-kim", "hash": "a" * 64, "back": "/"}, headers={**kim, **o}, follow_redirects=False
    )
    assert added.status_code == 303 and added.headers["location"] == "/"
    card = card_of(c.get("/", headers=kim).text)
    assert "Plug in the Kobo at kobo-kim. Tap Connect on it." in card and 'action="/settings/devices/add"' not in card


def test_once_live_the_books_that_need_you_are_said_above_the_list(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin"}
    c.get("/", headers=h)  # the reader is taken over from readers.yaml
    st = state.connect(str(tmp_path / "state.db"))
    st.execute("update reader set hardcover_live=1 where name='robin'")
    st.execute("update book set mode='on' where reader='robin'")
    st.commit()
    assert 'class="needsyou"' not in c.get("/", headers=h).text  # matched and sent fine: nothing to say
    st.execute("update book set hc_book_id=null, hc_how='none' where reader='robin' and content_id='old'")
    st.execute("update book set hc_error='Hardcover refused it' where reader='robin' and content_id='mine'")
    st.commit()
    page = c.get("/", headers=h).text
    band = page[page.index('<div class="needsyou"') : page.index("</div></div>", page.index('<div class="needsyou"'))]
    assert "2 books need you: 1 needs a Hardcover match, 1 could not be sent at the last sync." in band
    assert '<svg class="mk"' in band and 'class="act warn"' in band  # the blue circled query: a question for the reader
    assert '<a href="/?f=needs_match">Show the books that need a match</a>' in band
    assert 'href="/?f=needs_match">Show' not in c.get("/?f=needs_match", headers=h).text  # already there: no way to it
    # Before going live the card says what to do, not the band.
    st.execute("update reader set hardcover_live=0 where name='robin'")
    st.commit()
    page = c.get("/", headers=h).text
    assert 'class="needsyou"' not in page and 'id="start"' in page


def test_settings_has_the_few_on_top_and_the_rest_under_advanced(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    main = c.get("/settings", headers={"Remote-User": "robin"}).text
    main = main[main.index('<main class="cards"') : main.index("</main>")]
    assert re.findall(r"<h2[^>]*>([^<]+)<", main)[:3] == ["Settings", "You", "Hardcover"]
    # Without JavaScript Advanced is a heading over its cards; kobo.js turns the heading into a button that folds them.
    head = (
        '<h2 class="advhead" id="adv-h"><span class="advname">Advanced</span><button type="button" class="advtoggle" aria-expanded="false"'
    )
    assert head in main
    advanced = main[main.index('<div class="advbody" id="adv">') : main.index('<section class="card" id="check">')]
    for card in ("list", "collection", "devices", "stats", "export"):  # the links to them (/settings#list ...) keep working
        assert f'<section class="card" id="{card}">' in advanced, card
    assert 'id="hardcover"' not in advanced and main.index('id="hardcover"') < main.index('class="advanced"')  # on top
    assert main.index('id="check"') > main.index('class="advbody"')  # Check stays in sight, after it
    js = c.get("/static/kobo.js").text
    assert "location.hash" in js and "hashchange" in js and "aria-expanded" in js


def test_the_browser_sign_ins_way_back_is_not_there_on_a_server(tmp_path, monkeypatch):
    # Coming back to the page by the browser is for a reader's own computer only; a server signs in with a code.
    c = client(tmp_path, monkeypatch)
    assert c.get("/oauth/callback?code=a-code&state=x", headers={"Remote-User": "robin"}).status_code == 404


def test_sync_now_shows_the_sync_running_and_then_what_it_did(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin"}
    import lastread.web.app as web

    # While it runs: Syncing, what it is doing, a gauge that is that far; the page looks again by itself without JS.
    web.job.progress["robin"] = {"phase": "send", "done": 1, "total": 4}
    try:
        page = c.get("/", headers=h).text
        assert '<form class="syncnow" data-running="/sync/status">' in page and 'aria-busy="true"' in page
        assert "<span>Syncing</span>" in page and '<div class="bar syncbar" aria-hidden="true"><span style="--p:0.25">' in page
        assert '<noscript><meta http-equiv="refresh" content="3"></noscript>' in page
        d = c.get("/sync/status", headers=h).json()
        assert d == {"running": True, "text": "Checking 2 of 4", "part": 0.25}  # a dry run checks, a live one sends
        web.job.progress["robin"] = {"phase": "shelf", "done": 0, "total": 0}
        assert c.get("/sync/status", headers=h).json() == {"running": True, "text": "Reading your Hardcover shelf", "part": None}
    finally:
        web.job.progress.pop("robin", None)
    # Done: what it did, said once the list is back (kobo.js shows it after the reload it asked for).
    st = state.connect(str(tmp_path / "state.db"))
    st.execute(
        "insert into job (reader, started, finished, live, status, detail) values ('robin', '2026-10-03T20:26:14Z', '2026-10-03T20:26:21Z', 1, 'ok', ?)",
        (json.dumps({"sent": 1, "errors": 0}),),
    )
    st.commit()
    assert c.get("/sync/status", headers=h).json() == {"running": False, "kind": "ok", "text": "Done: 1 change sent to Hardcover."}
    page = c.get("/", headers=h).text
    assert "<span>Sync now</span>" in page and "refresh" not in page.split("</head>")[0]
    assert '<div class="syncdone" role="status" hidden>' in page and "Done: 1 change sent to Hardcover." in page


def test_row_mode_via_fetch_returns_json(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    r = c.post(
        "/mode",
        data={"ids": "old", "mode": "on"},
        headers={"Remote-User": "robin", "X-Requested-With": "fetch", "Origin": "https://kobo.example.org"},
    )
    d = r.json()
    assert r.status_code == 200 and d["syncs"] is True and d["action"] == "mark Read, finished 2021-05-01"
    # The row's redrawn pieces: a full line gauge, and what would be sent, as a mark and the words.
    assert 'class="bar done"' in d["book"] and "Finished 1 May 2021" in d["book"]
    assert d["status"].startswith('<div class="act next"><svg class="mk"') and d["status"].endswith(
        "<span>Would send: mark Read, finished 2021-05-01</span></div>"
    )
    # In the cell the change is drawn as a correction: nothing on the shelf yet, so only an insertion.
    assert '<span>Would send</span><span class="sr">: mark Read, finished 2021-05-01</span>' in d["hc"]
    assert (
        '<div class="fix" aria-hidden="true"><span class="swap"><ins>' in d["hc"]
        and "Read, finished 1 May 2021</ins>" in d["hc"]
        and "<s>" not in d["hc"]
    )


def test_pick_returns_to_the_row_with_filters(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    r = c.post(
        "/pick",
        data={"id": "mine", "choice": "80|300|Mine Now", "back": "f=reading&q=mine"},
        headers={"Remote-User": "robin", "Origin": "https://kobo.example.org"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/?f=reading&q=mine&at=mine#b-mine"


def test_a_page_opened_at_a_book_with_its_details_comes_back_to_the_list_alone(tmp_path, monkeypatch):
    """open --book lands with at= and open=details; the way back from an action on that page has neither."""
    c = client(tmp_path, monkeypatch)
    page = c.get("/?f=reading&at=mine&open=details", headers={"Remote-User": "robin"}).text
    assert 'name="back" value="f=reading"' in page


def test_page_has_theme_switch_chips_and_static_assets(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin"}
    page = c.get("/?f=finished", headers=h).text
    assert 'data-set="auto"' in page and "kobo-theme" in page  # switch + pre-paint script
    assert 'aria-current="true">Finished<b>1</b>' in page  # active chip with its count
    assert "Needs a match<b>0</b>" in page
    assert "Mine Now" not in page  # filtered out
    css = c.get("/static/kobo.css")
    assert css.status_code == 200 and '[data-theme="dark"]' in css.text and "prefers-color-scheme: dark" in css.text
    assert c.get("/static/fonts/AtkinsonHyperlegibleNext-latin.woff2").status_code == 200


def test_filters_never_leak_other_readers(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    st = state.connect(str(tmp_path / "state.db"))
    st.execute(
        "insert into book (reader, device, content_id, title, author, history, mode, state, status, percent) "
        "values ('other', 'k2', 'x', 'Someone Elses Reread', 'Z', 1, 'on', 'rereading', 1, 5)"
    )
    st.commit()
    for f in ("all", "reading", "on"):
        assert "Someone Elses Reread" not in c.get(f"/?f={f}", headers={"Remote-User": "robin"}).text


def test_candidate_labels_are_shortened(tmp_path, monkeypatch):
    import json

    c = client(tmp_path, monkeypatch)
    st = state.connect(str(tmp_path / "state.db"))
    long_title = "A Very Long Title " * 12
    st.execute(
        "update book set mode='on', hc_book_id=null, hc_how='uncertain', hc_candidates=? where content_id='mine'",
        (json.dumps([{"book_id": 9, "title": long_title, "authors": ["An Author With A Remarkably Long Name Indeed"], "pages": 100}]),),
    )
    st.commit()
    page = c.get("/details/mine", headers={"Remote-User": "robin", "X-Requested-With": "fetch"}).text
    label = page.split('<select name="choice"')[1].split("</option>")[0].split(">")[-1]
    assert len(label) <= 60 + 2 + 30 and "…" in label
    assert long_title.strip() in page  # full title kept in the value, so picking still stores it


def test_up_to_date_links_to_the_book_on_hardcover(tmp_path, monkeypatch):
    import json

    c = client(tmp_path, monkeypatch)
    st = state.connect(str(tmp_path / "state.db"))
    st.execute(
        "update book set mode='on', hc_book_id=20640, last_sent=? where content_id='old'",
        (json.dumps({"status": "read", "user_book_id": 5}),),
    )
    st.commit()
    h = {"Remote-User": "robin"}
    assert "Up to date on Hardcover" in c.get("/?f=finished", headers=h).text
    d = c.get("/details/old", headers={**h, "X-Requested-With": "fetch"}).text
    assert '<a href="https://hardcover.app/id/book/20640" target="_blank" rel="noopener noreferrer">' in d


def test_the_cover_in_details_is_asked_for_by_the_whole_id(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin"}
    c.get("/", headers=h)
    cid = "file:///mnt/onboard/Dune #2 - what next?.epub"
    st = state.connect(str(tmp_path / "state.db"))
    make_kobo(tmp_path / "more.sqlite", [OLD, MINE, (cid, "Dune 2", "Frank Herbert", "", 12, 1, "2026-09-29T10:00:00Z", 900)], [])
    state.import_books(st, "robin", "kobo1", kobo_db.read_books(kobo_db.open_db(str(tmp_path / "more.sqlite"))))
    st.execute("update book set image_id='cover-of-dune' where content_id=?", (cid,))
    st.commit()
    from urllib.parse import quote

    asked = "/cover/" + quote(cid, safe="")
    assert "#" not in asked and "?" not in asked
    details = c.get("/details/" + quote(cid, safe=""), headers={**h, "X-Requested-With": "fetch"}).text
    assert f'<img class="cover" src="{asked}"' in details  # as the list asks for it
    assert f'src="{asked}"' in c.get("/", headers=h).text


def test_hardcover_column_and_details(tmp_path, monkeypatch):
    import json

    c = client(tmp_path, monkeypatch)
    st = state.connect(str(tmp_path / "state.db"))
    st.execute(
        "update book set mode='on', hc_book_id=20640, hc_title='Old Finished', hc_format='Ebook', hc_format_id=4, hc_pages=300, last_sent=? where content_id='old'",
        (json.dumps({"status": "read", "user_book_id": 5, "finished": "2021-05-01", "at": "2026-09-30T10:00:00Z"}),),
    )
    st.execute(
        "update book set mode='on', hc_book_id=null, hc_how='uncertain', hc_candidates=? where content_id='mine'",
        (json.dumps([{"book_id": 9, "title": "Mine Now", "authors": ["C"], "pages": 100}]),),
    )
    st.commit()
    h = {"Remote-User": "robin"}
    page = c.get("/", headers=h).text
    # The cell: status with its mark, a quiet match line, a Details button; no forms in the row.
    assert re.search(r'<div class="act ok"><svg class="mk"[^>]*>.*?</svg><span>Up to date on Hardcover</span></div>', page)
    assert '<div class="sub">Old Finished, Ebook</div>' in page
    assert re.search(r'<div class="act warn"><svg class="mk"[^>]*>.*?</svg><span>Needs a Hardcover match</span></div>', page)
    assert '<ul class="legend" aria-label="What the marks mean">' in page  # every mark explained above the list
    assert page.count('class="details"') == 2 and "/pick" not in page.split("<dialog")[0]
    # The details fragment carries the facts and the actions.
    d = c.get("/details/old?back=f%3Dall", headers={**h, "X-Requested-With": "fetch"}).text
    assert "<h2>Old Finished</h2>" in d and 'href="https://hardcover.app/id/book/20640"' in d and "300 pages" in d
    assert "Read, 1 May 2021" in d and "Remove from Hardcover" in d and 'name="back" value="f=all"' in d
    d2 = c.get("/details/mine", headers={**h, "X-Requested-With": "fetch"}).text
    assert 'action="/pick"' in d2 and 'action="/research"' in d2 and "Needs a Hardcover match" in d2
    # Without JS: a page of its own, with a way back.
    full = c.get("/details/old", headers=h).text
    assert "<!doctype html>" in full and "Back to the list" in full
    assert c.get("/details/nope", headers=h).status_code == 404


def test_dialog_forms_answer_with_refreshed_details_and_row(tmp_path, monkeypatch):
    from lastread.engine import hardcover

    c = client(tmp_path, monkeypatch)
    st = state.connect(str(tmp_path / "state.db"))
    st.execute("update book set mode='on', hc_book_id=null, hc_how='none', hc_candidates='[]' where content_id='mine'")
    st.commit()
    h = {"Remote-User": "robin", "Origin": "https://kobo.example.org", "X-Requested-With": "fetch"}

    class Stub:
        def __init__(self, token, **kw):
            pass

        def search(self, q, n=3):
            return [{"book_id": 77, "title": "Mine Now", "authors": ["C"], "pages": 120, "slug": "m"}]

    monkeypatch.setattr(hardcover, "Client", Stub)
    monkeypatch.setattr(accounts, "token_for", lambda con, reader: "t")
    # Search Hardcover from the dialog: JSON with the refreshed dialog (now with a candidate) and the row.
    r = c.post("/research", data={"id": "mine", "q": "Mine Now", "back": "f=all"}, headers=h)
    assert r.status_code == 200
    d = r.json()
    assert '<option value="77|120|Mine Now"' in d["details"] and "Needs a Hardcover match" in d["hc"]
    # What the reader searched for stands a week: the search's time is kept as the book's last look (M2).
    assert st.execute("select hc_looked_at from book where content_id='mine'").fetchone()[0] >= state.now()[:10]
    # A search that finds nothing: the dialog says so and keeps the search box.
    monkeypatch.setattr(Stub, "search", lambda self, q, n=3: [])
    r = c.post("/research", data={"id": "mine", "q": "nothing like it", "back": "f=all"}, headers=h)
    assert r.status_code == 200 and "Hardcover found nothing for this book." in r.json()["details"]
    assert 'action="/research"' in r.json()["details"] and 'action="/pick"' not in r.json()["details"]
    assert "Hardcover found nothing" in c.get("/details/mine", headers=h).text
    monkeypatch.setattr(
        Stub, "search", lambda self, q, n=3: [{"book_id": 77, "title": "Mine Now", "authors": ["C"], "pages": 120, "slug": "m"}]
    )
    c.post("/research", data={"id": "mine", "q": "Mine Now", "back": "f=all"}, headers=h)
    # Search with nothing typed: Hardcover is not asked, and the books it found before stay to choose from.
    asked = []
    monkeypatch.setattr(Stub, "search", lambda self, q, n=3: asked.append(q) or [])
    for typed in ({"q": ""}, {"q": "   "}, {}):
        r = c.post("/research", data={"id": "mine", "back": "f=all", **typed}, headers=h)
        assert r.status_code == 200 and '<option value="77|120|Mine Now"' in r.json()["details"], typed
    assert asked == []
    # Use the candidate: the row's status moves on, the dialog shows the match.
    r = c.post("/pick", data={"id": "mine", "choice": "77|120|Mine Now", "back": "f=all"}, headers=h)
    d = r.json()
    assert "Would send" in d["status"] and "Mine Now" in d["hc"]
    assert 'href="https://hardcover.app/id/book/77"' in d["details"]
    # Without the fetch header the same post redirects to the row, as before.
    r = c.post(
        "/research",
        data={"id": "mine", "q": "x", "back": "f=all"},
        headers={k: v for k, v in h.items() if k != "X-Requested-With"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"].endswith("#b-mine")


def test_help_dialog_and_unread_wording(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    st = state.connect(str(tmp_path / "state.db"))
    st.execute("update book set mode='on', status=0, percent=0, finished_at='' where content_id='mine'")
    st.commit()
    page = c.get("/", headers={"Remote-User": "robin"}).text
    assert 'data-open="help"' in page and '<dialog id="help"' in page and "How Lastread works" in page
    assert "Unread on the Kobo, nothing to send yet" in page


def test_sync_now_and_refresh_keep_the_filtered_view(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin", "Origin": "https://kobo.example.org"}
    import lastread.web.app as web

    started = []
    monkeypatch.setattr(web.job, "start", lambda *a: started.append(a))
    page = c.get("/?f=on&q=mine&sort=title", headers=h).text
    # Sync now carries the view along; Refresh is a GET form with the same search, filter and sort.
    assert '<input type="hidden" name="back" value="f=on&amp;q=mine&amp;sort=title">' in page
    assert (
        '<form method="get" action="/"><input type="hidden" name="q" value="mine"><input type="hidden" name="f" value="on">'
        '<input type="hidden" name="sort" value="title"><button>Refresh</button></form>'
    ) in page
    r = c.post("/sync", data={"back": "f=on&q=mine&sort=title"}, headers=h, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?f=on&q=mine&sort=title" and len(started) == 1
    # Without a filter: the plain page, and a Refresh without parameters.
    assert c.post("/sync", headers=h, follow_redirects=False).headers["location"] == "/"
    assert '<form method="get" action="/"><button>Refresh</button></form>' in c.get("/", headers=h).text


def test_a_copy_that_does_not_speak_for_its_hardcover_book_says_so(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin"}
    st = state.connect(str(tmp_path / "state.db"))
    st.execute("update book set mode='on', hc_book_id=7")  # both are the same book on Hardcover; "mine" was read last
    st.commit()
    page = c.get("/", headers=h).text
    assert page.count("Hardcover follows the copy of this book you read last") == 1
    assert "mark Currently reading, 10%" in page and "mark Read, finished 2021-05-01" not in page
    assert "Hardcover follows the copy" in c.get("/details/old", headers=h).text
    assert "Hardcover follows the copy" not in c.get("/details/mine", headers=h).text


def test_the_same_book_on_two_kobos_is_one_book_on_the_page(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin"}
    k = tmp_path / "k2.sqlite"
    make_kobo(k, [("mine", "Mine Now", "C", "333", 60, 1, "2026-10-01T10:00:00Z", 900)], [])  # read on since, on the second Kobo
    st = state.connect(str(tmp_path / "state.db"))
    state.import_books(st, "robin", "kobo2", kobo_db.read_books(kobo_db.open_db(str(k))))
    page = c.get("/", headers=h).text
    assert page.count('id="b-mine"') == 1 and "60%" in page and "10%" not in page  # the Kobo it was read on last
    from lastread.booklist import filter_counts

    assert filter_counts(st, "robin", "")["all"] == 2  # old and mine, each once
    assert "60%" in c.get("/details/mine", headers=h).text
    r = c.post("/mode", data={"ids": "mine", "mode": "off"}, headers={**h, "x-requested-with": "fetch"})
    assert r.json()["syncs"] is False
    assert [r["mode"] for r in st.execute("select mode from book where content_id='mine'")] == ["off", "off"]


def shelf_of(tmp_path, n):
    """The reader's shelf grown to n books, copies of 'old' with their own ids, titles and last-read
    dates (b000 read longest ago); one book never opened."""
    st = state.connect(str(tmp_path / "state.db"))
    cols = [r[1] for r in st.execute("pragma table_info(book)")]
    old = dict(zip(cols, st.execute("select * from book where content_id='old'").fetchone(), strict=True))
    for i in range(n - 2):
        row = {
            **old,
            "content_id": f"b{i:03d}",
            "title": f"Title {i:03d}",
            "author": f"Author {i % 7}",
            "last_read": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z",
        }
        st.execute(f"insert into book ({','.join(cols)}) values ({','.join('?' * len(cols))})", [row[c] for c in cols])
    st.execute("update book set last_read=null where content_id='b005'")
    st.commit()


def test_the_list_sorts_either_way_and_a_book_never_opened_comes_last(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    shelf_of(tmp_path, 12)
    h = {"Remote-User": "robin"}

    def order(sort):
        return re.findall(r'<tr id="b-([^"]+)"', c.get(f"/?sort={sort}", headers=h).text)

    newest, oldest = order("last_read"), order("last_read_old")
    assert newest[-1] == oldest[-1] == "b005"  # never opened: last both ways
    assert newest[:-1] == list(reversed(oldest[:-1]))
    assert order("title_za") == list(reversed(order("title")))
    page = c.get("/", headers=h).text
    assert (
        '<option value="last_read" selected>Last read, newest first</option><option value="last_read_old">Last read, oldest first</option>'
        in page
    )
    assert order("nonsense") == newest  # an unknown order is the usual one


def test_a_long_list_shows_a_hundred_and_the_rest_on_asking(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    shelf_of(tmp_path, 254)
    h = {"Remote-User": "robin"}
    page = c.get("/", headers=h).text
    assert page.count('<tr id="b-') == 100 and "Set all 254 in this list to" in page  # Set all counts the whole list
    first = re.findall(r'<tr id="b-([^"]+)"', page)
    assert '<span class="shown">100 of 254 shown</span>' in page
    # Without JS: a link to the same view with more of it, landing on the first new book.
    link = re.search(r'<a class="morelink" href="([^"]+)" data-rows="([^"]+)">Show 100 more</a>', page)
    assert link and link.group(1).startswith("/?show=200#b-")
    two = c.get(link.group(1).split("#")[0], headers=h).text
    assert two.count('<tr id="b-') == 200 and "Show the last 54" in two
    assert re.findall(r'<tr id="b-([^"]+)"', two)[:100] == first  # the same list, longer
    assert '<input type="hidden" name="back" value="show=200">' in two  # an action from here comes back to 200
    # With JS: the next rows, the new end of the list, and the address the view now has.
    more = c.get(link.group(2).replace("&amp;", "&"), headers=h).json()
    assert more["rows"].count('<tr id="b-') == 100 and more["url"] == "/?show=200" and more["said"] == "100 more books shown."
    assert "Show the last 54" in more["more"]
    last = c.get("/rows?start=200", headers=h).json()
    assert last["rows"].count('<tr id="b-') == 54 and last["more"] == ""  # the end: no more to ask for
    # Back to a book beyond the first hundred, after an action: the list holds it.
    deep = re.findall(r'<tr id="b-([^"]+)"', c.get("/?show=300", headers=h).text)[230]
    back = c.post(
        "/pick",
        data={"id": deep, "choice": "9||Mine Now", "back": ""},
        headers={**h, "Origin": "https://kobo.example.org"},
        follow_redirects=False,
    )
    assert back.headers["location"] == f"/?at={deep}#b-{deep}"
    there = c.get(back.headers["location"].split("#")[0], headers=h).text
    # It stood 231st: the page shows up to the 300th, which on this shelf is all 254, and the way back keeps that.
    assert f'<tr id="b-{deep}"' in there and there.count('<tr id="b-') == 254 and 'name="back" value="show=254"' in there


def test_how_many_books_the_list_shows_at_first_is_the_readers_choice(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    shelf_of(tmp_path, 60)
    h = {"Remote-User": "robin", "Origin": "https://kobo.example.org"}
    settings = c.get("/settings", headers=h).text
    assert '<option value="100" selected>100</option><option value="0">All of them</option>' in settings  # the usual 100
    r = c.post("/settings/list", data={"size": "25"}, headers=h, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings?ok=list#list"
    page = c.get("/", headers=h).text
    assert page.count('<tr id="b-') == 25 and "25 of 60 shown" in page and ">Show 25 more</a>" in page
    assert "Set all 60 in this list to" in page  # Set all still takes the whole list
    more = c.get("/rows?start=25", headers=h).json()
    assert more["rows"].count('<tr id="b-') == 25 and "Show the last 10" in more["more"] and more["url"] == "/?show=50"
    # All of them: no end of the list to ask more from.
    c.post("/settings/list", data={"size": "0"}, headers=h)
    page = c.get("/", headers=h).text
    assert page.count('<tr id="b-') == 60 and 'class="more"' not in page
    # Only the four choices.
    assert c.post("/settings/list", data={"size": "7"}, headers=h).status_code == 400
    assert "Choose 25, 50, 100 or all of them." in c.post("/settings/list", data={"size": "lots"}, headers=h).text


def test_remove_from_hardcover_asks_first_without_js(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin", "Origin": "https://kobo.example.org"}
    c.get("/", headers=h)
    import lastread.web.app as web

    removed = []
    monkeypatch.setattr(web.hardcover, "Client", lambda token: None)
    monkeypatch.setattr(web.job, "remove", lambda con, reader, cid, hc: removed.append((reader, cid)))
    sent = {"id": "old", "back": "f=all"}
    r = c.post("/remove", data=sent, headers=h, follow_redirects=False)
    assert r.status_code == 200 and "<h2>Remove this book from your Hardcover shelf?</h2>" in r.text and removed == []
    assert '<input type="hidden" name="id" value="old">' in r.text and '<input type="hidden" name="confirmed" value="1">' in r.text
    assert '<a class="details" href="/?f=all&amp;at=old#b-old">Cancel</a>' in r.text  # back to the book's row
    assert c.post("/remove", data=sent | {"confirmed": "1"}, headers=h | {"Origin": "https://evil.example"}).status_code == 403
    assert c.post("/remove", data=sent | {"confirmed": "1"}, headers={"Origin": "https://kobo.example.org"}).status_code == 403
    assert removed == []
    r = c.post("/remove", data=sent | {"confirmed": "1"}, headers=h, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?f=all&at=old#b-old" and removed == [("robin", "old")]


def test_set_all_in_this_list_asks_first_without_js_and_takes_the_whole_list(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin", "Origin": "https://kobo.example.org"}
    page = c.get("/?f=history", headers=h).text
    # The list goes as its search and filter, with the count the reader saw; no list of ids.
    assert '<input type="hidden" name="f" value="history"><input type="hidden" name="n" value="2">' in page
    assert "Set all 2 in this list to" in page and 'name="ids" value="old,mine"' not in page
    # No "confirmed": a page with the question, and nothing changed yet.
    r = c.post("/mode", data={"f": "history", "n": "2", "mode": "on", "back": "f=history", "bulk": "1"}, headers=h, follow_redirects=False)
    assert r.status_code == 200 and "Change sync to On for all 2 books in this list?" in r.text
    assert '<input type="hidden" name="n" value="2">' in r.text and '<input type="hidden" name="confirmed" value="1">' in r.text
    assert '<a class="details" href="/?f=history">Cancel</a>' in r.text
    assert "mark Read, finished 2021-05-01" not in c.get("/", headers=h).text
    # The list no longer holds what was counted: nothing changes, and the page says why.
    r = c.post("/mode", data={"f": "history", "n": "3", "mode": "on", "back": "f=history", "bulk": "1", "confirmed": "1"}, headers=h)
    assert (
        r.status_code == 409
        and "The list changed, so nothing was set" in r.text
        and "It held 3 books when you chose, and holds 2 now" in r.text
    )
    assert "mark Read, finished 2021-05-01" not in c.get("/", headers=h).text
    # Confirmed (the page's button, or kobo.js after its dialog): changed, back to the same view.
    r = c.post(
        "/mode",
        data={"f": "history", "n": "2", "mode": "on", "back": "f=history", "bulk": "1", "confirmed": "1"},
        headers=h,
        follow_redirects=False,
    )
    assert r.status_code == 303 and r.headers["location"] == "/?f=history"
    assert "mark Read, finished 2021-05-01" in c.get("/", headers=h).text
    assert c.post("/mode", data={"mode": "nonsense", "bulk": "1"}, headers=h).status_code == 400


def test_a_rows_switches_have_a_button_when_there_is_no_javascript(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin", "Origin": "https://kobo.example.org"}
    page = c.get("/", headers=h).text
    forms = re.findall(r'<form method="post" action="/(mode|state)"[^>]*>(.*?)</form>', page, re.S)
    rows = [body for action, body in forms if "bulk" not in body]
    assert len(rows) == 4 and all("<noscript><button>Set</button></noscript>" in body for body in rows)  # two books, two switches each
    # ... and the form such a button sends is taken as it is: saved, and back to the list.
    r = c.post("/mode", data={"ids": "old", "mode": "on", "back": "f=history"}, headers=h, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/?f=history")
    r = c.post("/state", data={"id": "old", "state": "finished", "date": "2021-05-02", "back": ""}, headers=h, follow_redirects=False)
    assert r.status_code == 303


def test_the_list_says_what_it_is_to_someone_who_cannot_see_it(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin"}
    page = c.get("/", headers=h).text
    assert '<h2 class="pagehead">Books</h2>' in page
    assert '<table class="books" role="table" aria-label="Books">' in page and page.count('role="columnheader"') == 4
    assert (
        page.count('<tr id="b-') == page.count('role="row"') - 1 == 2 and page.count('role="cell"') == 8
    )  # laid out as cards on a phone, a table all the same
    assert '<meta name="theme-color" content="#1c1c1a" media="(prefers-color-scheme: light)">' in page
    alone = c.get("/details/old", headers=h).text
    assert '<main class="dpage"><h1 class="sr">Lastread</h1>' in alone


def test_pages_are_compressed_and_what_does_not_change_is_kept(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    h = {"Remote-User": "robin", "Accept-Encoding": "gzip"}
    page = c.get("/", headers=h)
    assert page.headers["content-encoding"] == "gzip" and "Old Finished" in page.text
    assert "content-encoding" not in c.get("/", headers={"Remote-User": "robin", "Accept-Encoding": "identity"}).headers
    css = c.get("/static/kobo.css?v=1", headers=h)
    assert css.headers["content-encoding"] == "gzip" and css.headers["cache-control"] == "max-age=31536000, immutable"
    font = c.get("/static/fonts/AtkinsonHyperlegibleNext-latin.woff2", headers=h)  # compressed already: left alone, kept a week
    assert "content-encoding" not in font.headers and font.headers["cache-control"] == "max-age=604800" and len(font.content) > 20000
    assert c.get("/static/nothing.css", headers=h).status_code == 404


def test_every_text_the_page_asks_for_exists():
    """A text that is missing only shows when its branch runs: here, a book Hardcover found nothing for."""
    import pathlib
    import re

    from lastread.web.strings import T

    src = pathlib.Path(__file__).resolve().parents[1] / "src" / "lastread"
    asked = set()
    for path in src.rglob("*.py"):
        text = path.read_text()
        # T["name"], and T["one" if ... else "other"]. A name made at run time (T["ok_" + ok]) is not looked at.
        asked |= {name for _, name in re.findall(r"""\bT\[(["'])([a-z0-9_]+)\1\]""", text)}
        for one, other in re.findall(r"""\bT\[["']([a-z0-9_]+)["'] if [^\]]*? else ["']([a-z0-9_]+)["']\]""", text):
            asked |= {one, other}
    assert len(asked) > 150 and sorted(asked - set(T)) == []


def test_a_run_cut_off_by_a_restart_says_so_once_the_server_is_back(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    import lastread.web.app as web

    st = state.connect(str(tmp_path / "state.db"))
    st.execute("insert into job (reader, started, live, status) values ('robin', '2026-10-03T20:26:14Z', 1, 'running')")
    st.commit()
    web.end_interrupted_runs()
    assert c.get("/sync/status", headers={"Remote-User": "robin"}).json() == {
        "running": False,
        "kind": "err",
        "text": "The sync stopped: Interrupted by a restart of the server",
    }
    assert st.execute("select count(*) from job where status='running' or finished is null").fetchone()[0] == 0


def test_every_answer_says_what_a_browser_may_do_with_it(tmp_path, monkeypatch):
    """A second lock: should a title or a name ever reach the page as HTML,
    the browser still runs no script of it, and no other site can show the
    page in a frame."""
    c = client(tmp_path, monkeypatch)
    me = {"Remote-User": "robin"}
    seen = {}
    for path, who in (("/", me), ("/settings", me), ("/static/kobo.js", {}), ("/healthz", {}), ("/", {}), ("/nothing-here", me)):
        r = c.get(path, headers=who)
        assert r.headers["x-content-type-options"] == "nosniff", path
        seen[path, bool(who)] = r.headers["content-security-policy"]
    assert len(set(seen.values())) == 1
    rules = dict(rule.strip().split(" ", 1) for rule in r.headers["content-security-policy"].split(";"))
    assert rules["default-src"] == rules["base-uri"] == rules["frame-ancestors"] == "'none'"
    assert "unsafe" not in rules["script-src"] and "http" not in r.headers["content-security-policy"]
    # Connecting to Hardcover, and a sign-in that ran out at the proxy, answer a form with another site's address.
    assert "form-action" not in rules


def test_the_only_script_in_the_page_is_the_one_the_browser_is_told_of(tmp_path, monkeypatch):
    c = client(tmp_path, monkeypatch)
    for path in ("/", "/settings", "/admin", "/details/old"):
        r = c.get(path, headers={"Remote-User": "robin"})
        assert r.status_code == 200, path
        for script in re.findall(r"<script>(.*?)</script>", r.text, re.S):
            told = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
            assert f"'sha256-{told}'" in r.headers["content-security-policy"], path
        assert not re.search(r"<[a-z][^>]*\son[a-z]+\s*=", r.text), path  # onchange= and the like do not run any more
