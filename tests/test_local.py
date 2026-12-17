"""Local mode: the whole sync on the reader's own computer, and the page
that is started for the occasion. A folder plays the Kobo, an in-memory
Hardcover plays Hardcover, and the computer's seams are the stand-ins from
test_computer."""

import importlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace

import httpx
import pytest

from lastread import cli
from lastread.computer import config, history, macos, page, runner
from lastread.computer.platform import HARDCOVER, UPLOAD
from lastread.engine import hardcover, job, kobo_db, state
from lastread.server import accounts
from tests import client_at, said
from tests.kobo_fixture import BOOKS
from tests.test_computer import FakeComputer, FakeMac, members, plug_in
from tests.test_epub import ISBN, an_epub
from tests.test_hardcover import FakeHC

VERSION = "N36XXXXXXXX,4.9.77,6.0.274403,4.9.77,4.9.77,00000000-0000-0000-0000-000000000393\n"
TOKEN = "eyJhbGciOi.made-up-hardcover-token.xyz"
LOCAL = config.Config(set_up=True)  # local mode: set up, no server


def catalogue():
    """Hardcover knows the eight store books by ISBN."""
    return {
        f"97800000000{n:02d}": {
            "id": 10 + n,
            "book_id": 100 + n,
            "isbn_13": f"97800000000{n:02d}",
            "pages": 300,
            "title": f"Made-up Book {n}",
        }
        for n in range(8)
    }


def kobo(home):
    db = plug_in(home)
    with open(os.path.join(os.path.dirname(db), "version"), "w") as fh:
        fh.write(VERSION)
    return db


def st(home):
    return state.connect(str(home / "state" / "state.db"))


def writes(fake):
    return [c for c in fake.calls if c[0] in ("insert_ub", "update_ub", "insert_read", "update_read", "delete_ub")]


# ---------- the Kobo's own description ----------
def test_what_the_kobo_says_about_itself(home):
    db = kobo(home)
    mount = os.path.dirname(os.path.dirname(db))
    d = kobo_db.device(mount)
    assert (d.serial, d.software, d.model) == ("N36XXXXXXXX", "6.0.274403", "Kobo Clara Colour")
    assert d.name.startswith("kobo-") and len(d.name) == 13 and "N36" not in d.name  # stable, and not the serial
    assert kobo_db.device(mount).name == d.name
    with open(os.path.join(mount, ".kobo", "version"), "w") as fh:
        fh.write("SN123,4.9.77,7.1.0,4.9.77,4.9.77,00000000-0000-0000-0000-000000000999\n")
    other = kobo_db.device(mount)
    assert (other.software, other.model) == ("7.1.0", "model 999") and other.name != d.name
    for text in ("", "just-a-serial\n", "a,b\n"):
        with open(os.path.join(mount, ".kobo", "version"), "w") as fh:
            fh.write(text)
        assert kobo_db.device(mount).software == ""
    os.unlink(os.path.join(mount, ".kobo", "version"))
    assert kobo_db.device(mount) == kobo_db.Device() and kobo_db.Device().name == "kobo"


# ---------- a sync on this computer ----------
def test_plug_in_dry_run_live_collection_and_then_nothing(home):
    db = kobo(home)
    mac = FakeComputer(home / "Volumes")
    hc = FakeHC(isbn=catalogue())

    # Not connected yet: the books are imported, nothing else.
    first = runner.sync(mac, LOCAL)
    assert (first.ok, first.message) == (True, "9 books updated. Not connected to Hardcover yet: connect on the page.")
    con = st(home)
    assert tuple(con.execute("select count(*), count(distinct device) from book where reader = 'me'").fetchone()) == (9, 1)
    assert con.execute("select device from device").fetchone()[0] == kobo_db.device(str(home / "Volumes" / "KOBOeReader")).name
    assert tuple(con.execute("select is_admin, hardcover_live from reader where name = 'me'").fetchone()) == (0, 0)
    assert os.listdir(home / "scratch") == [] and not os.path.exists(home / "state" / "snapshots")
    assert runner.sync(mac, LOCAL).message == ""  # plugged in again: nothing new, nothing said

    # A token, and three books switched on: still a dry run until the reader goes live.
    mac.set_secret(HARDCOVER, TOKEN)
    state.set_mode(con, "me", BOOKS[:3], "on")
    dry = runner.sync(mac, LOCAL, hardcover_client=hc)
    assert dry.message == "3 would be sent to Hardcover (dry run)." and writes(hc) == []
    accounts.set_collection(con, "me", "On Hardcover")
    con.execute("update reader set hardcover_live = 1 where name = 'me'")
    con.commit()

    live = runner.sync(mac, LOCAL, hardcover_client=hc)
    assert live.message == "3 sent to Hardcover. Collection 'On Hardcover': 3 books (+3, -0). Eject before unplugging."
    assert len(hc.books) == 3 and members(db, "On Hardcover") == set(BOOKS[:3])
    assert open(home / "state" / "last-message.txt").read().startswith("Kobo synced\n3 sent to Hardcover.")

    # Again, twice: nothing is sent, nothing is written, nothing is said.
    sent, on_kobo = len(writes(hc)), open(db, "rb").read()
    for _ in range(2):
        again = runner.sync(mac, LOCAL, hardcover_client=hc)
        assert (again.ok, again.message) == (True, "")
    assert len(writes(hc)) == sent and open(db, "rb").read() == on_kobo and os.listdir(home / "scratch") == []

    # The token is in the computer's secret store and nowhere else.
    for name in os.listdir(home / "state"):
        path = home / "state" / name
        if path.is_file():
            assert TOKEN.encode() not in path.read_bytes(), name
    assert mac.secrets == {HARDCOVER: TOKEN} and mac.ejected == []


def test_a_state_database_deleted_since_the_last_sync_has_the_kobo_read_again(home):
    kobo(home)
    mac = FakeComputer(home / "Volumes")
    assert runner.sync(mac, LOCAL).message.startswith("9 books updated.")
    os.remove(home / "state" / "state.db")
    assert runner.sync(mac, LOCAL).message.startswith("9 books updated.")  # the Kobo had not changed, but here nothing was left
    assert st(home).execute("select count(*) from book").fetchone()[0] == 9
    # Deleted, and made again before the next plug-in by something that only opens it (the page, `token`).
    os.remove(home / "state" / "state.db")
    st(home).close()
    assert runner.sync(mac, LOCAL).message.startswith("9 books updated.")
    assert st(home).execute("select count(*) from book").fetchone()[0] == 9
    assert runner.sync(mac, LOCAL).message == ""  # and then, as ever, nothing to do


def test_a_book_marked_read_gets_a_notification_of_its_own_with_its_cover(home, monkeypatch, capsys):
    from lastread.web import covers

    kobo(home)
    mac = FakeComputer(home / "Volumes")
    hc = FakeHC(isbn=catalogue())
    runner.sync(mac, LOCAL)
    mac.set_secret(HARDCOVER, TOKEN)
    con = st(home)
    state.set_mode(con, "me", BOOKS[:3], "on")
    state.set_state(con, "me", BOOKS[2], "finished", "2026-10-01")
    con.execute("update book set image_id='cover-2' where content_id=?", (BOOKS[2],))
    con.commit()
    monkeypatch.setattr(covers, "download", lambda image_id, size="thumb": b"\xff\xd8jpeg")

    assert runner.sync(mac, LOCAL, hardcover_client=hc).finished == []  # a dry run marks nothing
    con.execute("update reader set hardcover_live = 1 where name = 'me'")
    con.commit()
    live = runner.sync(mac, LOCAL, hardcover_client=hc)
    assert [b["title"] for b in live.finished] == ["Made-up Book 2"]  # the other two are being read, not finished
    assert live.finished[0]["cover"] == str(home / "state" / "covers" / "cover-2.jpg") and os.path.exists(live.finished[0]["cover"])

    # Started by the trigger: the sync's notification, then one for the finished book, with its cover.
    monkeypatch.setattr(runner, "sync", lambda computer, **kw: live)
    cli.main(["sync", "--trigger", "mount"], computer=mac)
    assert mac.told[-2:] == [(live.title, live.message), ("Finished: Made-up Book 2", "Marked as read on your Hardcover shelf.")]
    assert mac.pictures[-2:] == ["", live.finished[0]["cover"]]
    # The app's window reads them from the sync's last line.
    cli.main(["sync", "--trigger", "app", "--steps"], computer=mac)
    done = json.loads(capsys.readouterr().out.splitlines()[-1])["done"]
    assert done["finished"] == live.finished


def test_a_book_put_on_the_kobo_by_hand_is_found_by_the_isbn_in_its_file(home):
    kobo(home)
    an_epub(home / "Volumes" / "KOBOeReader" / "A Sideloaded Book.epub", f"<dc:identifier>urn:isbn:{ISBN}</dc:identifier>")
    mac = FakeComputer(home / "Volumes")
    hc = FakeHC(isbn={ISBN: {"id": 7, "book_id": 70, "isbn_13": ISBN, "pages": 250, "title": "A Sideloaded Book"}})
    runner.sync(mac, LOCAL)
    mac.set_secret(HARDCOVER, TOKEN)
    con = st(home)
    state.set_mode(con, "me", ["file:///mnt/onboard/A Sideloaded Book.epub"], "on")
    runner.sync(mac, LOCAL, hardcover_client=hc)
    got = con.execute("select isbn, hc_how, hc_book_id from book where content_id like 'file://%'").fetchone()
    assert tuple(got) == (ISBN, "isbn", 70)


def test_a_new_collection_name_replaces_the_old_collection_and_a_cleared_one_removes_it(home):
    db = kobo(home)
    mac = FakeComputer(home / "Volumes")
    runner.sync(mac, LOCAL)
    con = st(home)
    state.set_mode(con, "me", BOOKS[:2], "on")
    accounts.set_collection(con, "me", "First name")
    assert runner.sync(mac, LOCAL).message == "Collection 'First name': 2 books (+2, -0). Eject before unplugging."
    accounts.set_collection(con, "me", "Second name")
    out = runner.sync(mac, LOCAL)
    assert out.message == "Collection 'First name' removed. Collection 'Second name': 2 books (+2, -0). Eject before unplugging."
    assert members(db, "First name") == set() and members(db, "Second name") == set(BOOKS[:2])
    assert runner.sync(mac, LOCAL).message == ""
    accounts.set_collection(con, "me", "")
    assert runner.sync(mac, LOCAL).message == "Collection 'Second name' removed. Eject before unplugging."
    assert members(db, "Second name") == set() and members(db, "Holiday") == {BOOKS[0], BOOKS[5]}  # the reader's own: untouched
    assert runner.sync(mac, LOCAL).message == ""


def test_without_a_kobo_only_the_hardcover_half_runs(home):
    kobo(home)
    mac = FakeComputer(home / "Volumes")
    mac.set_secret(HARDCOVER, TOKEN)
    hc = FakeHC(isbn=catalogue())
    runner.sync(mac, LOCAL, hardcover_client=hc)
    con = st(home)
    state.set_mode(con, "me", BOOKS[:1], "on")
    con.execute("update reader set hardcover_live = 1, kobo_collection = 'On Hardcover' where name = 'me'")
    con.commit()
    shutil.rmtree(home / "Volumes" / "KOBOeReader")  # unplugged
    assert runner.sync(mac, LOCAL, hardcover_client=hc, trigger="mount") == runner.Outcome(True)  # some other volume: nothing
    assert writes(hc) == []
    out = runner.sync(mac, LOCAL, hardcover_client=hc)  # asked for: Hardcover gets what was waiting
    assert out.message == "1 sent to Hardcover." and len(hc.books) == 1
    clicked = runner.sync(mac, LOCAL, hardcover_client=hc, trigger="app")  # Sync now in the Mac app: an answer all the same
    assert (clicked.ok, clicked.message) == (True, "No Kobo plugged in, and nothing else to do.")
    assert runner.sync(mac, config.Config()).message == "Not set up yet: run `lastread setup`."


def test_a_kobo_unplugged_halfway(home, monkeypatch):
    db = kobo(home)
    mac = FakeComputer(home / "Volumes")
    mac.set_secret(HARDCOVER, TOKEN)
    hc = FakeHC(isbn=catalogue())
    runner.sync(mac, LOCAL, hardcover_client=hc)
    con = st(home)
    state.set_mode(con, "me", BOOKS[:2], "on")
    con.execute("update reader set hardcover_live = 1, kobo_collection = 'On Hardcover' where name = 'me'")
    con.commit()
    real = job.run

    def unplugged_during_the_hardcover_half(*a, **kw):
        os.rename(home / "Volumes" / "KOBOeReader", home / "unplugged")
        return real(*a, **kw)

    monkeypatch.setattr(job, "run", unplugged_during_the_hardcover_half)
    out = runner.sync(mac, LOCAL, hardcover_client=hc)
    assert out.ok and out.message == (
        "2 sent to Hardcover. Collection not updated: The Kobo was unplugged before the collection could be written."
    )
    assert "Eject" not in out.message and os.listdir(home / "scratch") == []
    # Plugged in again: Hardcover already has them, the collection catches up.
    monkeypatch.setattr(job, "run", real)
    os.rename(home / "unplugged", home / "Volumes" / "KOBOeReader")
    out = runner.sync(mac, LOCAL, hardcover_client=hc)
    assert out.message == "Collection 'On Hardcover': 2 books (+2, -0). Eject before unplugging." and members(db, "On Hardcover") == set(
        BOOKS[:2]
    )


def test_a_kobo_plugged_in_while_a_sync_runs_is_read_before_that_sync_ends(home):
    """Sync now without a Kobo, and the Kobo plugged in while Hardcover is being
    asked: the sync the plug-in starts finds one running and leaves (F4). It
    leaves word, and the one that runs reads the Kobo before it ends."""
    db = kobo(home)
    volume, aside = home / "Volumes" / "KOBOeReader", home / "unplugged"
    mac = FakeComputer(home / "Volumes")
    mac.set_secret(HARDCOVER, TOKEN)
    word = home / "state" / "kobo-plugged-in"

    def read_on(percent, book):
        con = sqlite3.connect(str(db).replace(str(volume), str(aside)) if aside.exists() else db)
        con.execute("update content set ___PercentRead = ? where ContentID = ?", (percent, book))
        con.commit()
        con.close()

    class Meanwhile(FakeHC):
        """A Hardcover during whose answer something happens at the computer, once."""

        then = None

        def shelf(self):
            self.asked += 1
            if self.then:
                then, self.then = self.then, None
                then()
                self.left.append(runner.sync(mac, LOCAL, trigger="mount", hardcover_client=FakeHC()))  # what the plug-in starts
            return super().shelf()

    hc = Meanwhile(isbn=catalogue())

    def sync(then=None):
        hc.then, hc.asked, hc.left = then, 0, []
        return runner.sync(mac, LOCAL, hardcover_client=hc)

    assert sync().message == "9 books updated."
    con = st(home)
    con.execute("update book set mode = 'on' where reader = 'me'")
    con.execute("update reader set hardcover_live = 1 where name = 'me'")
    con.commit()
    assert "sent to Hardcover." in sync().message and sync().message == ""  # the shelf is made; nothing left to say

    os.rename(volume, aside)
    read_on(77, BOOKS[4])
    out = sync(lambda: os.rename(aside, volume))
    assert hc.left == [runner.Outcome(True)]  # it left quietly, as before
    assert out.ok and out.message == "1 book updated. 1 sent to Hardcover." and hc.asked == 2 and not word.exists()
    assert st(home).execute("select percent from book where content_id = ?", (BOOKS[4],)).fetchone()[0] == 77
    assert [(h["trigger"], h["message"]) for h in history._lines()[-2:]] == [("hand", ""), ("mount", out.message)]

    # The same Kobo, as this sync read it (a second volume of it mounting starts a sync too): not read twice.
    assert sync(lambda: None).message == "" and hc.asked == 1 and hc.left == [runner.Outcome(True)] and not word.exists()
    # The same Kobo, read on since this sync read it: read once more.
    assert sync(lambda: read_on(88, BOOKS[5])).message == "1 book updated. 1 sent to Hardcover." and hc.asked == 2
    # Word left over from a sync that was killed says nothing to the next one, which looks for the Kobo itself.
    word.write_text("")
    assert sync().message == "" and hc.asked == 1 and not word.exists()
    # A sync that leaves without a Kobo of its own has no word to leave.
    os.rename(volume, aside)
    sync(lambda: None)
    assert hc.left == [runner.Outcome(True)] and hc.asked == 1 and not word.exists()


def test_hardcover_trouble_is_said_and_the_books_are_still_imported(home):
    kobo(home)
    mac = FakeComputer(home / "Volumes")
    mac.set_secret(HARDCOVER, TOKEN)

    class Down(FakeHC):
        def editions_by_isbn(self, isbns):
            raise hardcover.HardcoverError(
                "Hardcover could not be reached (timed out). Nothing is lost: the next sync carries on", "unreachable"
            )

    assert runner.sync(mac, LOCAL, hardcover_client=FakeHC()).message == "9 books updated."
    st(home).execute("update book set mode = 'on' where reader = 'me'").connection.commit()
    out = runner.sync(mac, LOCAL, hardcover_client=Down())
    assert out.message == "Hardcover could not be reached (timed out). Nothing is lost: the next sync carries on."
    assert (out.ok, out.title) == (False, "Kobo read, Hardcover not reached")
    assert st(home).execute("select count(*) from book where reader = 'me'").fetchone()[0] == 9


def test_a_sync_that_did_not_reach_hardcover_is_a_sync_that_failed(home, capsys, monkeypatch):
    """What the Kobo said is kept, but the sync did not do what it is for: the
    notification, the history, the app's window and the exit code say so."""
    kobo(home)
    mac = FakeComputer(home / "Volumes")
    mac.set_secret(HARDCOVER, TOKEN)
    why = "Hardcover could not be reached (timed out). Nothing is lost: the next sync carries on"

    class Down(FakeHC):
        def __init__(self, token="", **kw):
            super().__init__(isbn=catalogue())

        def editions_by_isbn(self, isbns):
            raise hardcover.HardcoverError(why, "unreachable")

    runner.sync(mac, LOCAL, hardcover_client=FakeHC())
    st(home).execute("update book set mode = 'on' where reader = 'me'").connection.commit()
    config.save(LOCAL)
    monkeypatch.setattr(hardcover, "Client", Down)
    # By hand: the step said why, once; the command still ends as one that failed.
    with pytest.raises(SystemExit) as ended:
        cli.main(["sync"], computer=mac)
    out = said(capsys)
    assert ended.value.code == 1 and out.count("Hardcover could not be reached") == 1 and "ok Kobo" in out
    # By the trigger: the notification's title says which half did not happen.
    with pytest.raises(SystemExit):
        cli.main(["sync", "--trigger", "mount"], computer=mac)
    assert mac.told[-1] == ("Kobo read, Hardcover not reached", why + ".")
    last = history._lines()[-1]
    assert (last["ok"], last["title"], last["trigger"]) == (False, "Kobo read, Hardcover not reached", "mount")
    # In the app's window: the same, on the sync's last line.
    with pytest.raises(SystemExit):
        cli.main(["sync", "--trigger", "app", "--steps"], computer=mac)
    done = json.loads(capsys.readouterr().out.splitlines()[-1])["done"]
    assert (done["ok"], done["title"], done["message"]) == (False, "Kobo read, Hardcover not reached", why + ".")
    # A connection that cannot be used is the same failure; no Kobo plugged in, and the title does not name one.
    monkeypatch.setattr(
        page.KeptToken, "usable", lambda self: (_ for _ in ()).throw(hardcover.HardcoverError("Connect again under Settings", "token"))
    )
    out = runner.sync(mac, LOCAL)
    assert (out.ok, out.title, out.message) == (False, "Kobo read, Hardcover not reached", "Connect again under Settings.")
    os.rename(home / "Volumes" / "KOBOeReader", home / "unplugged")
    assert runner.sync(mac, LOCAL).title == "Hardcover not reached"
    # Not connected yet is not a failure: there is nothing to reach.
    monkeypatch.undo()
    mac.delete_secret(HARDCOVER)
    assert runner.sync(mac, LOCAL).ok


# ---------- the page, in local mode ----------
PORT = 45678
BASE = f"http://127.0.0.1:{PORT}"
ORIGIN = {"Origin": BASE}


@pytest.fixture
def local(home, monkeypatch):
    """The app in local mode, with the stand-in computer. Yields (web, computer, a client that came through `open`)."""
    monkeypatch.setenv("KHS_MODE", "local")
    monkeypatch.setenv("KHS_PAGE_PORT", str(PORT))
    monkeypatch.setenv("KHS_DATA", str(home / "state"))
    monkeypatch.setenv("KHS_HOST", "127.0.0.1")
    monkeypatch.delenv("KHS_TRUSTED_PROXIES")
    os.makedirs(home / "state")
    config.save(config.Config())
    import lastread.web.app as web

    importlib.reload(web)
    mac = FakeComputer(home / "Volumes")
    web.local._computer = mac
    c = visitor(web)
    assert c.get(f"/?k={page.new_key()}", follow_redirects=False).status_code == 303
    yield web, mac, c
    accounts.token_store = None


def visitor(web, address=("127.0.0.1", 50001), base=BASE):
    c = client_at(web.app, address)
    c.base_url = base
    return c


def test_the_page_wants_the_key_from_open(local):
    web, mac, inside = local
    stranger = visitor(web)  # another program on this computer: it can reach the port, and nothing more
    for path in ("/", "/settings", "/static/kobo.css", "/cover/x"):
        r = stranger.get(path)
        assert (r.status_code, "lastread open" in r.text) == (403, True), path
    assert stranger.get("/?k=guessed").status_code == 403
    assert stranger.get("/healthz").text == "ok"

    key = page.new_key()
    r = stranger.get(f"/settings?ok=profile&k={key}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings?ok=profile"  # the key leaves the address bar
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and key not in cookie
    assert stranger.get("/settings").status_code == 200
    # A key works once, and not after a minute.
    assert visitor(web).get(f"/?k={key}").status_code == 403
    old = page.new_key()
    past = time.time() - 61
    os.utime(os.path.join(config.state_dir(), "page-keys", os.listdir(os.path.join(config.state_dir(), "page-keys"))[0]), (past, past))
    assert visitor(web).get(f"/?k={old}").status_code == 403 and os.listdir(os.path.join(config.state_dir(), "page-keys")) == []
    # With the cookie, the page is the usual one, for the one built-in reader.
    home_page = inside.get("/")
    assert (
        home_page.status_code == 200
        and "Tap Connect on the Kobo. The first sync reads your books." in home_page.text
        and "On this computer:" in home_page.text
    )
    assert 'href="/admin"' not in home_page.text


def connection(tmp_path, uid, table="{:08X}:{:04X}", here=PORT, there=50001):
    """The kernel's list of connections with one in it, made by `uid` (as /proc/net/tcp has it)."""
    loopback = int.from_bytes(socket.inet_aton("127.0.0.1"), sys.byteorder)
    ends = " ".join(table.format(loopback, port) for port in (there, here))
    path = tmp_path / "tcp"
    path.write_text(f"  sl  local_address rem_address   st ...\n   0: {ends} 01 00000000:00000000 00:00000000 00000000 {uid:5} 0 1 1\n")
    return (str(tmp_path / "not-there"), str(path))


@pytest.mark.parametrize("table", ["{:08X}:{:04X}", "0000000000000000FFFF0000{:08X}:{:04X}"])
def test_a_key_another_user_of_the_computer_read_is_no_use_to_them(local, tmp_path, monkeypatch, table):
    """The link with the key is an argument of the program that opens it, and
    everyone on the computer can read those."""
    web, mac, inside = local
    key = page.new_key()
    monkeypatch.setattr(page, "CONNECTIONS", connection(tmp_path, os.getuid() + 1, table))
    assert visitor(web).get(f"/?k={key}").status_code == 403
    monkeypatch.setattr(page, "CONNECTIONS", connection(tmp_path, os.getuid(), table))  # and it is still good for the reader
    assert visitor(web).get(f"/?k={key}", follow_redirects=False).status_code == 303


def test_the_key_works_where_the_computer_does_not_say_whose_a_connection_is(local, tmp_path, monkeypatch):
    web, mac, inside = local
    for tables in (
        (str(tmp_path / "not-there"),),  # a Mac
        connection(tmp_path, os.getuid() + 1, there=50002),  # someone else's, to the page
        connection(tmp_path, os.getuid() + 1, here=PORT + 1),  # from the same port, to another program
        connection(tmp_path, 0),  # root's: it can read the reader's files anyway
    ):
        monkeypatch.setattr(page, "CONNECTIONS", tables)
        assert visitor(web).get(f"/?k={page.new_key()}", follow_redirects=False).status_code == 303, tables


@pytest.mark.skipif(not os.path.exists("/proc/net/tcp"), reason="only Linux says whose a connection is")
def test_the_computer_says_whose_a_connection_is():
    with socket.create_server(("127.0.0.1", 0)) as server:
        here = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", here)) as there:
            assert page.made_by(there.getsockname()[1], here) == os.getuid()
        with socket.socket(socket.AF_INET6) as six:  # an IPv6 socket is listed elsewhere, also when it reaches 127.0.0.1
            six.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            six.connect(("::ffff:127.0.0.1", here))
            assert page.made_by(six.getsockname()[1], here) == os.getuid()
    assert page.made_by(1, 2) is None


def test_only_from_this_computer_to_its_own_address_and_from_its_own_pages(local):
    web, mac, inside = local
    session = inside.cookies.get(page.COOKIE)
    # Not from another computer, even with the cookie.
    lan = visitor(web, address=("10.0.0.50", 50001))
    lan.cookies.set(page.COOKIE, session)
    assert lan.get("/").status_code == 403 and "only for the person at this computer" in lan.get("/").text
    # Not under another name: a website cannot point a name of its own at this port and be answered.
    for host in ("evil.example", f"localhost:{PORT}", "127.0.0.1:1", "127.0.0.1"):
        r = inside.get("/", headers={"Host": host})
        assert r.status_code == 403, host
    # A change must come from this page: other websites, and other local servers (another port), are refused.
    for origin in (None, "https://evil.example", "http://127.0.0.1:9999", f"http://localhost:{PORT}", "null"):
        r = inside.post(
            "/settings/profile", data={"display_name": "Mallory"}, headers={"Origin": origin} if origin else {}, follow_redirects=False
        )
        assert r.status_code == 403, origin
    for route in web.app.routes:  # and that goes for everything that changes something
        for method in getattr(route, "methods", set()) - {"GET", "HEAD", "OPTIONS"}:
            r = inside.request(method, route.path, headers={"Origin": "https://evil.example"}, follow_redirects=False)
            assert r.text in ("cross-origin form refused", "Not there in local mode."), (method, route.path)
    assert inside.post("/settings/profile", data={"display_name": "Sam"}, headers=ORIGIN, follow_redirects=False).status_code == 303
    assert "Sam" in inside.get("/settings").text and "Mallory" not in inside.get("/settings").text


def test_what_local_mode_does_not_have(local):
    web, mac, inside = local
    for method, path in (("PUT", "/upload"), ("GET", "/collection"), ("GET", "/api/stats/me"), ("POST", "/signup"), ("GET", "/admin"),
                         ("POST", "/admin/role"), ("POST", "/settings/devices/add"), ("POST", "/settings/stats/token")):  # fmt: skip
        r = inside.request(method, path, headers=ORIGIN)
        assert (r.status_code, r.text) == (404, "Not there in local mode."), path
    settings = inside.get("/settings").text
    assert "This computer" in settings and "Devices" not in settings and "stats" not in settings.lower() and "Logins" not in settings
    advanced = settings[settings.index('<div class="advbody" id="adv">') : settings.index('<section class="card" id="check">')]
    assert all(f'<section class="card" id="{card}">' in advanced for card in ("list", "collection", "export", "computer"))
    assert accounts.get(st_of(web), "me")["is_admin"] == 0


def st_of(web):
    return state.connect(os.path.join(web.DATA, "state.db"))


def test_the_token_goes_to_the_secret_store_from_the_page(local, monkeypatch):
    web, mac, inside = local

    class Stub:
        def __init__(self, token, **kw):
            assert token == TOKEN

        def whoami(self):
            return {"id": 1, "username": "sam"}

    monkeypatch.setattr(hardcover, "Client", Stub)
    assert "Not connected yet" in inside.get("/settings").text
    r = inside.post("/settings/token", data={"token": "Bearer " + TOKEN}, headers=ORIGIN)
    assert r.status_code == 200 and "Connected to Hardcover as @sam" in r.text and TOKEN not in r.text
    assert mac.secrets == {HARDCOVER: TOKEN}
    assert TOKEN.encode() not in open(os.path.join(web.DATA, "state.db"), "rb").read()
    assert tuple(st_of(web).execute("select hardcover_token_enc, hardcover_user from reader").fetchone()) == (None, "sam")
    # Live, eject, and back.
    assert (
        inside.post("/settings/live", data={"live": "1", "confirmed": "1"}, headers=ORIGIN, follow_redirects=False).headers["location"]
        == "/settings?ok=live"
    )
    assert (
        inside.post("/settings/eject", data={"eject": "1"}, headers=ORIGIN, follow_redirects=False).headers["location"]
        == "/settings?ok=eject_on#computer"
    )
    assert config.load().eject_after_sync is True and "The Kobo is ejected after a sync" in inside.get("/settings").text
    inside.post("/settings/eject", data={"eject": "0"}, headers=ORIGIN)
    assert config.load().eject_after_sync is False
    inside.post("/settings/token/remove", data={"confirmed": "1"}, headers=ORIGIN)
    assert mac.secrets == {} and st_of(web).execute("select hardcover_live from reader").fetchone()[0] == 0


def test_the_check_card_in_local_mode_looks_at_the_kobo_too(local, monkeypatch):
    web, mac, inside = local
    kobo(web_home(web))
    mac.set_secret(HARDCOVER, TOKEN)

    class Stub:
        def __init__(self, token, **kw):
            assert token == TOKEN

        def whoami(self):
            return {"id": 1, "username": "sam"}

    monkeypatch.setattr(hardcover, "Client", Stub)
    page_before = inside.get("/settings").text
    assert ">Check now</button>" in page_before and "with the Kobo plugged in, the Kobo too" in page_before
    r = inside.post("/settings/check", headers=ORIGIN)
    assert r.status_code == 200 and TOKEN not in r.text
    for line in (
        "<b>Setup</b> Local mode: everything happens on this computer.",
        "<b>Hardcover</b> Hardcover is reachable and accepts the token: it is @sam&#x27;s.",
        "<b>Kobo</b> Found at ",
        "<b>Database</b> The Kobo&#x27;s database can be read: 9 books on it.",
        "<b>Kobo software</b> Database version 222 is one this tool was tested with (Kobo software 6.0.274403).",
        "<b>Trigger</b> No trigger on this computer.",
        "run <code>lastread sync</code> with the Kobo plugged in",
    ):
        assert line in r.text, line
    assert inside.post("/settings/check").status_code == 403  # not without the page's own Origin


def test_sync_now_on_the_page_is_the_whole_sync(local, monkeypatch):
    web, mac, inside = local
    asked = []
    monkeypatch.setattr(web.runner, "sync", lambda computer, *a, **kw: asked.append(computer))
    r = inside.post("/sync", data={"back": "f=on"}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?f=on"
    for _ in range(50):
        if asked:
            break
        time.sleep(0.02)
    assert asked == [mac]


def test_books_show_up_on_the_local_page_after_a_sync(local):
    web, mac, inside = local
    kobo(web_home(web))
    runner.sync(mac, config.load())
    books = inside.get("/").text
    assert "Made-up Book 3" in books and "Kobo read" in books and "Not connected to Hardcover yet" in books
    assert (
        inside.post("/mode", data={"ids": BOOKS[0], "mode": "on"}, headers={**ORIGIN, "X-Requested-With": "fetch"}).json()["syncs"] is True
    )


def test_the_local_page_downloads_the_reading_too(local):
    web, mac, inside = local
    kobo(web_home(web))
    runner.sync(mac, config.load())
    assert 'action="/settings/export"' in inside.get("/settings").text
    r = inside.get("/settings/export")
    assert r.status_code == 200 and len(r.json()["books"]) == 9 and r.json()["reader"] == "me"
    assert visitor(web).get("/settings/export").status_code in (401, 403)  # without this run's cookie: nothing


def web_home(web):
    import pathlib

    return pathlib.Path(web.DATA).parent


def test_local_mode_cannot_be_started_half_open(home, monkeypatch):
    monkeypatch.setenv("KHS_MODE", "local")
    monkeypatch.setenv("KHS_DATA", str(home / "state"))
    monkeypatch.delenv("KHS_PAGE_PORT", raising=False)
    import lastread.web.app as web

    importlib.reload(web)
    with pytest.raises(RuntimeError, match="lastread open"), client_at(web.app):
        pass
    accounts.token_store = None
    # And the server mode of the same code is untouched by all this.
    monkeypatch.delenv("KHS_MODE")
    importlib.reload(web)
    assert web.local is None and accounts.token_store is None


def test_the_real_page_process(home):
    """`open` starts the page as a process of its own: loopback only, a file
    that says where it is, and the same gate."""
    env = {**os.environ, "KHS_HOME": str(home / "state")}
    env.pop("KHS_TRUSTED_PROXIES", None)
    os.makedirs(home / "state")
    config.save(config.Config())
    proc = subprocess.Popen([sys.executable, "-m", "lastread", "page"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        info = None
        for _ in range(150):
            info = page.running()
            if info:
                break
            assert proc.poll() is None, proc.stderr.read().decode()[-600:]
            time.sleep(0.1)
        assert info and info["pid"] == proc.pid and oct(os.stat(home / "state" / "page.json").st_mode)[-3:] == "600"
        url = f"http://127.0.0.1:{info['port']}"
        listening = subprocess.run(["ss", "-ltnH"], capture_output=True, text=True).stdout if shutil.which("ss") else ""
        if listening:
            assert f"127.0.0.1:{info['port']}" in listening and f"0.0.0.0:{info['port']}" not in listening
        assert httpx.get(url + "/healthz").text == "ok" and httpx.get(url + "/").status_code == 403
        with httpx.Client(follow_redirects=True) as browser:
            r = browser.get(f"{url}/?k={page.new_key()}")
            assert r.status_code == 200 and "Lastread" in r.text and str(r.url) == url + "/"
            assert browser.get(url + "/static/kobo.css").status_code == 200
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert page.running() is None and not os.path.exists(home / "state" / "page.json")


def test_a_page_file_left_behind_is_not_a_page_that_runs(home):
    """A page that was killed, or a computer that lost power, leaves page.json;
    by the next time its process number can be a program that lives."""
    os.makedirs(home / "state")
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    port = held.getsockname()[1]
    (home / "state" / "page.json").write_text(json.dumps({"port": port, "pid": os.getpid()}))
    try:
        assert page.running() is None  # the process is there, nothing listens on the port
        held.listen()
        assert page.running() == {"port": port, "pid": os.getpid()}
    finally:
        held.close()
    assert page.running() is None


def test_the_page_stops_by_itself_when_nobody_uses_it(home):
    env = {**os.environ, "KHS_HOME": str(home / "state"), "KHS_PAGE_IDLE_SECONDS": "1"}
    os.makedirs(home / "state")
    config.save(config.Config())
    proc = subprocess.Popen([sys.executable, "-m", "lastread", "page"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if page.running():
                break
            time.sleep(0.1)
        assert page.running()
        assert proc.wait(timeout=15) == 0  # nobody came: it went away
    finally:
        if proc.poll() is None:
            proc.kill()
    assert page.running() is None and not os.path.exists(home / "state" / "page.json")


def test_open_reuses_the_running_page_or_starts_one(home, monkeypatch):
    os.makedirs(home / "state")
    started = []
    monkeypatch.setattr(page, "start", lambda: started.append(1) or {"port": 4000, "pid": os.getpid()})
    assert page.running() is None
    first = page.link()
    assert first.startswith("http://127.0.0.1:4000/?k=") and started == [1]
    with socket.socket() as up:  # a page that answers on its port
        up.bind(("127.0.0.1", 0))
        up.listen()
        port = up.getsockname()[1]
        with open(home / "state" / "page.json", "w") as fh:
            fh.write(f'{{"port": {port}, "pid": {os.getpid()}}}')
        assert page.link().startswith(f"http://127.0.0.1:{port}/?k=") and started == [1]  # found it, did not start another
    with open(home / "state" / "page.json", "w") as fh:
        fh.write('{"port": 4002, "pid": 999999999}')  # a page that is gone
    assert page.running() is None and page.link().startswith("http://127.0.0.1:4000/") and started == [1, 1]


def test_the_page_is_started_as_isolated_as_this_process_was(home, monkeypatch):
    os.makedirs(home / "state")
    started = []
    monkeypatch.setattr(page.subprocess, "Popen", lambda args, **kw: started.append(args))
    monkeypatch.setattr(page, "running", lambda: {"port": 4000, "pid": os.getpid()})
    for isolated, expected in ((1, ["-I", "-B"]), (0, [])):  # the Mac app's Python, and a plain install
        monkeypatch.setattr(page.sys, "flags", SimpleNamespace(isolated=isolated, dont_write_bytecode=isolated))
        page.start()
        assert started[-1] == [page.sys.executable, *expected, "-m", "lastread", "page"]


# ---------- the commands ----------
def test_setup_token_status_open_in_local_mode(home, monkeypatch, capsys):
    kobo(home)
    mac = FakeComputer(home / "Volumes")
    with pytest.raises(SystemExit, match="--server or --local, not both"):
        cli.main(["setup", "--local", "--server", "https://kobo.example.org"], computer=mac)
    with pytest.raises(SystemExit, match="run setup first"):
        cli.main(["token"], computer=mac)
    cli.main(["setup"], computer=mac)  # no server anywhere: local mode
    out = said(capsys)
    assert "ok Mode Local mode: everything happens on this computer." in out and mac.triggers and UPLOAD not in mac.secrets
    assert "ok Trigger Plugging in the Kobo starts a sync." in out and "Next 1. `lastread token` connects to Hardcover." in out
    assert config.load().mode == "local"

    class Stub(FakeHC):
        def __init__(self, token, **kw):
            if token != TOKEN:
                raise hardcover.HardcoverError("Hardcover does not accept your token", "token")
            super().__init__(isbn=catalogue())

        def whoami(self):
            return {"id": 7, "username": "sam"}

    monkeypatch.setattr(hardcover, "Client", Stub)
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("wrong-token\n"))
    with pytest.raises(SystemExit, match="does not accept your token. Nothing was stored"):
        cli.main(["token"], computer=mac)
    assert mac.secrets == {}
    monkeypatch.setattr("sys.stdin", io.StringIO(f"Bearer {TOKEN}\n"))
    cli.main(["token"], computer=mac)
    assert said(capsys) == "ok Stored. Hardcover knows you as @sam."
    assert mac.secrets == {HARDCOVER: TOKEN} and accounts.token_store is None

    cli.main(["sync"], computer=mac)  # the real engine, with the stub for Hardcover: matching fails softly
    capsys.readouterr()
    cli.main(["status"], computer=mac)
    status = said(capsys)
    assert "ok Mode Local mode: everything on this computer" in status and "ok Token Hardcover token present" in status
    assert "note Sending Dry run; 0 of 9 books switched on" in status
    assert "(Kobo Clara Colour, software 6.0.274403), database version 222 (tested)" in status and TOKEN not in status
    monkeypatch.setattr(page, "link", lambda: "http://127.0.0.1:4000/?k=abc")
    cli.main(["open"], computer=mac)
    assert mac.opened == ["http://127.0.0.1:4000/?k=abc"]

    state.bind_account(st(home), "me", {"id": 3, "username": "sam_before"})  # the books went to another account
    cli.main(["token", "--start-over"], computer=mac)
    assert said(capsys) == (
        "ok Started over: what was put on the shelf of @sam_before is forgotten here. "
        "The next sync puts your books on the connected account's shelf."
    )
    assert state.hardcover_account(st(home), "me") is None
    cli.main(["token", "--remove"], computer=mac)
    assert mac.secrets == {} and "back in dry run" in said(capsys)
    # Switching to a server and back keeps the two apart.
    cli.main(["setup", "--server", "https://kobo.example.org"], computer=mac)
    assert config.load().mode == "server" and UPLOAD in mac.secrets
    with pytest.raises(SystemExit, match="set on the server's page"):
        cli.main(["token"], computer=mac)
    cli.main(["setup", "--local"], computer=mac)
    assert config.load().mode == "local"
    installed = len(mac.triggers)
    cli.main(["setup", "--no-trigger"], computer=mac)  # only the settings
    assert len(mac.triggers) == installed and "note Trigger No trigger installed" in said(capsys)
    mac.set_secret(HARDCOVER, TOKEN)
    cli.main(["uninstall", "--purge"], computer=mac)
    assert mac.secrets == {} and not os.path.exists(home / "state")


def test_setup_in_local_mode_on_a_mac_makes_no_upload_token(home, capsys):
    fake = FakeMac()
    mac = macos.MacOS(run=fake, home=str(home), volumes=str(home / "Volumes"))
    cli.main(["setup", "--local"], computer=mac)
    assert fake.keychain == {} and len(fake.ran("osacompile")) == 1 and "Local mode" in capsys.readouterr().out
    assert os.path.exists(home / "Library/LaunchAgents/org.gargleblaster.kobo-hardcover-sync.agent.plist")
    mac.set_secret(HARDCOVER, TOKEN)  # a Hardcover token is made of characters the Keychain helper takes
    assert fake.keychain == {("kobo-hardcover-sync", "hardcover"): TOKEN}  # the keychain item keeps its name


def test_the_state_database_never_holds_the_token(home):
    """Also not by another road: the server's encrypted column stays empty in local mode."""
    kobo(home)
    mac = FakeComputer(home / "Volumes")
    mac.set_secret(HARDCOVER, TOKEN)
    runner.sync(mac, LOCAL, hardcover_client=FakeHC(isbn=catalogue()))
    con = sqlite3.connect(home / "state" / "state.db")
    assert con.execute("select hardcover_token_enc from reader").fetchall() == [(None,)]
