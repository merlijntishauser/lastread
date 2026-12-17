"""What the Mac app's window reads from the tool (docs/plans/2026-10-24-mac-app-window-design.md):
the JSON answers of status, doctor, history and settings, the steps of a
sync, and the history behind them. The samples in packaging/macos/samples
are what the app is built against; each answer here has their shape."""

import contextlib
import fcntl
import http.server
import json
import os
import pathlib
import threading
from datetime import datetime, timedelta

import pytest

from lastread import cli
from lastread.computer import config, history, runner
from lastread.computer.platform import UPLOAD
from lastread.engine import state
from tests.kobo_fixture import BOOKS
from tests.test_computer import FakeComputer, plug_in, register, server  # noqa: F401 (the fixture)
from tests.test_local import LOCAL, kobo

SAMPLES = pathlib.Path(__file__).resolve().parents[1] / "packaging" / "macos" / "samples"


def sample(name: str):
    return json.loads((SAMPLES / name).read_text())


def same_shape(found, wanted, where="answer") -> None:
    """The same keys at every level, and values of the same kind; None
    stands in for anything (a Kobo not plugged in, no sync yet)."""
    if found is None or wanted is None:
        return
    assert type(found) is type(wanted), f"{where}: {type(found).__name__}, the sample has {type(wanted).__name__}"
    if isinstance(wanted, dict):
        assert found.keys() == wanted.keys(), f"{where}: {sorted(found)} against {sorted(wanted)}"
        for key in wanted:
            same_shape(found[key], wanted[key], f"{where}.{key}")
    elif isinstance(wanted, list) and found and wanted:
        for item in found:
            same_shape(item, wanted[0], f"{where}[]")


def answer(capsys, *argv, computer, exits=None) -> dict:
    if exits is None:
        cli.main(list(argv), computer=computer)
    else:
        with pytest.raises(SystemExit) as ended:
            cli.main(list(argv), computer=computer)
        assert ended.value.code == exits
    return json.loads(capsys.readouterr().out)


@pytest.fixture
def mac(home, server):  # noqa: F811
    """A computer in server mode with the Kobo plugged in."""
    plug_in(home)
    computer = FakeComputer(home / "Volumes")
    register(server, computer)
    config.save(config.Config(server=server.url))
    return computer


# ---------- the history ----------
def test_every_sync_is_kept_but_not_a_volume_that_was_no_kobo(home, server):  # noqa: F811
    computer = FakeComputer(home / "Volumes")
    register(server, computer)
    cfg = config.Config(server=server.url)
    runner.sync(computer, cfg, trigger="mount")  # some other volume
    runner.sync(computer, cfg, trigger="app")  # clicked, no Kobo: an answer, but no sync
    assert history.syncs() == []

    plug_in(home)
    runner.sync(computer, cfg, trigger="mount")
    runner.sync(computer, cfg, trigger="app")  # nothing new
    with open(home / "state" / "sync.lock", "w") as held:  # another sync is running: this one is not one
        fcntl.flock(held, fcntl.LOCK_EX)
        runner.sync(computer, cfg, trigger="app")
    newest, first = history.syncs()
    assert (first["trigger"], first["ok"], first["title"], first["message"]) == ("mount", True, "Kobo synced", "9 books updated.")
    assert (newest["trigger"], newest["ok"], newest["message"]) == ("app", True, "")  # kept as it was: nothing to tell
    assert datetime.fromisoformat(newest["at"]).tzinfo is not None
    assert "Made-up" not in (home / "state" / history.FILE).read_text()  # what the notification said, never a book


def test_the_last_hundred_are_kept_and_a_broken_line_is_skipped(home):
    os.makedirs(config.state_dir())
    start = datetime(2026, 10, 1, 8, 0)
    for n in range(history.KEPT + 5):
        history.record(True, "Kobo synced", f"{n} books updated.", "mount", now=start + timedelta(minutes=n))
    kept = history.syncs()
    assert len(kept) == history.KEPT
    assert (kept[0]["message"], kept[-1]["message"]) == (f"{history.KEPT + 4} books updated.", "5 books updated.")
    with open(home / "state" / history.FILE, "a") as fh:
        fh.write('{"at": "2026-10-')  # cut short, as by a full disk
    assert len(history.syncs()) == history.KEPT


# ---------- the answers ----------
def test_status_answers_at_once_with_the_last_sync(mac, home, capsys):
    found = answer(capsys, "status", "--json", computer=mac)
    same_shape(found, sample("status.json"))
    assert (found["mode"], found["last_sync"], found["kobo"]) == ("server", None, str(home / "Volumes" / "KOBOeReader"))
    # Before there was a history: the last thing a sync said.
    (home / "state" / "last-message.txt").write_text("Kobo synced\n11 books updated.\n\n24 Oct 2026, 10:22\n")
    last = answer(capsys, "status", "--json", computer=mac)["last_sync"]
    assert (last["title"], last["message"], last["at"][:16]) == ("Kobo synced", "11 books updated.", "2026-10-24T10:22")
    runner.sync(mac, config.load(), trigger="mount")
    last = answer(capsys, "status", "--json", computer=mac)["last_sync"]
    same_shape(last, sample("status.json")["last_sync"])
    assert (last["trigger"], last["message"]) == ("mount", "9 books updated.")


def test_status_says_when_a_sync_started_elsewhere_is_running(mac, home, capsys):
    assert answer(capsys, "status", "--json", computer=mac)["syncing"] == ""
    seen = []  # what the window would see halfway through a sync the Kobo started
    runner.sync(mac, config.load(), trigger="mount", on_step=lambda row: seen.append(runner.running()))
    assert seen and set(seen) == {"mount"}
    assert runner.running() == "" and not (home / "state" / runner.RUNNING).exists()

    # Only the lock counts: a marker left by a sync that was killed says nothing.
    (home / "state" / runner.RUNNING).write_text("mount")
    assert answer(capsys, "status", "--json", computer=mac)["syncing"] == ""
    with open(home / "state" / runner.LOCK, "w") as held:  # a sync, in another process, that has not written its marker yet
        fcntl.flock(held, fcntl.LOCK_EX)
        (home / "state" / runner.RUNNING).unlink()
        assert answer(capsys, "status", "--json", computer=mac)["syncing"] == "hand"
        cli.main(["status"], computer=mac)
        assert "A sync is running now" in capsys.readouterr().out


def test_status_in_local_mode_counts_the_books_for_the_overview(home, capsys):
    computer = FakeComputer(home / "Volumes")
    config.save(LOCAL)
    assert answer(capsys, "status", "--json", computer=computer)["books"] is None  # nothing read from a Kobo yet
    kobo(home)
    runner.sync(computer, LOCAL)
    found = answer(capsys, "status", "--json", computer=computer)
    same_shape(found, sample("status-local.json"))
    assert found["books"] == {"total": 9, "on": 0, "next": 0, "needs_match": 0, "live": False, "user": "", "collection": ""}
    con = state.connect(str(home / "state" / "state.db"))
    state.set_mode(con, "me", BOOKS[:3], "on")
    con.close()
    books = answer(capsys, "status", "--json", computer=computer)["books"]
    assert (books["on"], books["next"]) == (3, 3)  # not matched yet: the next sync looks them up


def test_books_answers_every_book_with_its_row_and_details(home, capsys, monkeypatch):
    from lastread.web import covers

    computer = FakeComputer(home / "Volumes")
    config.save(LOCAL)
    assert answer(capsys, "books", "--json", computer=computer)["books"] == []  # nothing read from a Kobo yet
    kobo(home)
    runner.sync(computer, LOCAL)
    con = state.connect(str(home / "state" / "state.db"))
    state.set_mode(con, "me", BOOKS[:3], "on")
    con.execute("update book set image_id = 'cover-' || substr(content_id, -1) where content_id in (?, ?)", BOOKS[:2])
    con.commit()
    con.close()
    found = answer(capsys, "books", "--json", computer=computer)
    same_shape(found, sample("books.json"))
    books = found["books"]
    assert len(books) == 9 and all(b["cover"] == "" for b in books)  # none fetched yet
    on = [b for b in books if b["syncs"]]
    assert len(on) == 3 and all("on" in b["filters"] and b["status"]["kind"] == "next" for b in on)
    for each in found["sorts"]:
        assert sorted(each["order"]) == list(range(9)), each["key"]
    newest = found["sorts"][0]
    assert newest["key"] == "last_read" and newest["order"] == list(range(9))  # the list itself comes newest read first
    assert [k for k, _ in found["words"]["legend"]] == ["next", "wait", "ok", "stet", "warn", "err", "none"]

    fetched = []
    monkeypatch.setattr(covers, "download", lambda image_id, size="thumb": fetched.append(image_id) or b"\xff\xd8jpeg")
    with_covers = answer(capsys, "books", "--covers", "--json", computer=computer)["books"]
    assert sorted(fetched) == sorted({f"cover-{c[-1]}" for c in BOOKS[:2]})  # only the books with a cover on Kobo
    assert [os.path.exists(b["cover"]) for b in with_covers if b["cover"]] == [True] * len(fetched)
    answer(capsys, "books", "--covers", "--json", computer=computer)
    assert len(fetched) == len(set(BOOKS[:2]))  # kept: not fetched again

    # A cover large, for Covers: only when asked, fetched once and kept.
    sizes = []
    monkeypatch.setattr(covers, "download", lambda image_id, size="thumb": sizes.append(size) or b"\xff\xd8large")
    assert "large" not in answer(capsys, "book", BOOKS[0], "--json", computer=computer)
    large = answer(capsys, "book", BOOKS[0], "--large-cover", "--json", computer=computer)["large"]
    assert large.endswith(".large.jpg") and open(large, "rb").read() == b"\xff\xd8large"
    assert answer(capsys, "book", BOOKS[0], "--large-cover", "--json", computer=computer)["large"] == large and sizes == ["large"]
    assert answer(capsys, "book", BOOKS[5], "--large-cover", "--json", computer=computer)["large"] == ""  # no cover on Kobo

    cli.main(["books"], computer=computer)
    assert "Made-up" in capsys.readouterr().out  # in a terminal: the titles, each with its status line

    config.save(config.Config(server="https://kobo.example.org"))
    with pytest.raises(SystemExit, match="no upload token: run setup again"):  # server mode asks the server, with this computer's token
        cli.main(["books", "--json"], computer=computer)


def test_book_changes_what_the_page_changes_and_answers_the_book(home, capsys, monkeypatch):
    from lastread.computer.platform import HARDCOVER
    from lastread.engine import hardcover
    from tests.test_hardcover import FakeHC
    from tests.test_local import TOKEN

    computer = FakeComputer(home / "Volumes")
    config.save(LOCAL)
    kobo(home)
    runner.sync(computer, LOCAL)
    one, two = BOOKS[:2]
    hits = [{"book_id": 77, "title": "Made-up Book 0", "pages": 210, "authors": ["Someone"], "also": ["x"]}]
    hc = FakeHC(search={"Made-up": hits})
    real = hardcover.Client

    def client(token, **kw):
        real(token)  # refuses no token as Hardcover's client does
        return hc

    monkeypatch.setattr(hardcover, "Client", client)

    found = answer(capsys, "book", one, "--sync", "on", "--json", computer=computer)
    same_shape(found, sample("book.json"))
    assert found["book"]["syncs"] and "on" in found["book"]["filters"] and found["books"]["on"] == 1

    changed = answer(capsys, "book", one, "--state", "finished", "--date", "2026-10-01", "--json", computer=computer)["book"]
    assert (changed["state"], changed["state_date"]) == ("finished", "2026-10-01")
    # An app from before 0.31.0 sends the finish date along when the State becomes Rereading: not taken as its start.
    again = answer(capsys, "book", one, "--state", "rereading", "--date", "2026-10-01", "--json", computer=computer)["book"]
    assert (again["state"], again["state_date"]) == ("rereading", "")
    changed = answer(capsys, "book", one, "--state", "finished", "--date", "2026-10-02", "--json", computer=computer)["book"]
    assert (changed["state"], changed["state_date"]) == ("finished", "2026-10-02")
    with pytest.raises(SystemExit, match="date must be YYYY-MM-DD"):
        cli.main(["book", one, "--state", "finished", "--date", "1 Oct"], computer=computer)
    assert answer(capsys, "book", one, "--state", "want", "--date", "2026-10-01", "--json", computer=computer)["book"]["state_date"] == ""

    # A match: looked for on Hardcover, then one of what it found is taken.
    with pytest.raises(SystemExit, match="Not connected to Hardcover"):
        cli.main(["book", one, "--search", "Made-up Book"], computer=computer)
    computer.set_secret(HARDCOVER, TOKEN)
    looked = answer(capsys, "book", one, "--search", "Made-up Book", "--json", computer=computer)["book"]
    assert looked["details"]["candidates"] == [{"id": 77, "title": "Made-up Book 0", "author": "Someone"}]
    with pytest.raises(SystemExit, match="not one of the books it could be"):
        cli.main(["book", one, "--pick", "78"], computer=computer)
    picked = answer(capsys, "book", one, "--pick", "77", "--json", computer=computer)["book"]
    assert picked["details"]["link"] == "https://hardcover.app/id/book/77" and picked["details"]["candidates"] == []
    with pytest.raises(SystemExit, match="has its match already"):
        cli.main(["book", one, "--search", "Made-up"], computer=computer)

    # Off the shelf: Hardcover is asked to delete it, and the book stops syncing.
    con = state.connect(str(home / "state" / "state.db"))
    con.execute("update book set last_sent=? where content_id=?", (json.dumps({"user_book_id": 501, "status": "read"}), one))
    con.commit()
    gone = answer(capsys, "book", one, "--remove", "--json", computer=computer)["book"]
    assert ("delete_ub", 501) in hc.calls and not gone["syncs"] and not gone["details"]["on_shelf"]

    with pytest.raises(SystemExit, match="no book with the id"):
        cli.main(["book", "nothing-like-it", "--json"], computer=computer)

    # Set all, through the page's filter and search; only while the list holds what was counted.
    with pytest.raises(SystemExit, match="holds 9 books now, not 8: nothing was changed"):
        cli.main(["books", "--sync", "on", "--filter", "all", "--expect", "8"], computer=computer)
    assert sum(b["syncs"] for b in answer(capsys, "books", "--json", computer=computer)["books"]) == 0
    every = answer(capsys, "books", "--sync", "on", "--filter", "all", "--expect", "9", "--json", computer=computer)["books"]
    assert all(b["syncs"] for b in every)
    answer(capsys, "books", "--sync", "off", "--filter", "all", "--search", "Made-up Book 1", "--json", computer=computer)
    off = {b["id"] for b in answer(capsys, "books", "--json", computer=computer)["books"] if not b["syncs"]}
    assert two in off and one not in off
    with pytest.raises(SystemExit, match="--filter is one of"):
        cli.main(["books", "--sync", "on", "--filter", "mine"], computer=computer)


def test_the_first_run_and_going_live_in_local_mode(home, capsys):
    from lastread.computer.platform import HARDCOVER
    from tests.test_local import TOKEN

    computer = FakeComputer(home / "Volumes")
    computer.in_app = True
    config.save(LOCAL)
    kobo(home)
    nothing = answer(capsys, "books", "--json", computer=computer)  # before the Kobo was read: Getting started all the same
    assert [s["state"] for s in nothing["start"]["steps"]] == ["now", "later", "later", "later"] and nothing["needs_you"] is None
    said = runner.sync(computer, LOCAL).message
    assert said.endswith("Not connected to Hardcover yet: connect in the app.")  # the app's words, where there is no page to go to
    start = answer(capsys, "books", "--json", computer=computer)["start"]
    steps = start["steps"]
    assert [s["title"] for s in steps] == ["Connect to Hardcover", "Plug in your Kobo", "Choose your books", "Go live"]
    assert [s["state"] for s in steps] == ["now", "done", "later", "later"]
    assert [s["action"] for s in steps] == ["connect", "", "", "go_live"] and not start["can_go_live"]  # Go live waits for the connection
    assert steps[0]["text"] == "You approve on Hardcover itself; nothing to copy." and steps[1]["text"] == "9 books from your Kobo."

    found = answer(capsys, "settings", "--json", computer=computer)
    same_shape(found, sample("settings.json"))
    assert found["live"] is False
    with pytest.raises(SystemExit, match="connect to Hardcover first"):
        cli.main(["settings", "--set", "live=true"], computer=computer)
    computer.set_secret(HARDCOVER, TOKEN)
    start = answer(capsys, "books", "--json", computer=computer)["start"]
    assert [s["state"] for s in start["steps"]] == ["done", "done", "now", "later"] and start["can_go_live"]
    assert start["steps"][2]["action"] == "show_books" and start["steps"][2]["text"].startswith("Books read before")
    con = state.connect(str(home / "state" / "state.db"))
    state.set_mode(con, "me", BOOKS[:2], "on")
    con.close()
    changed = answer(capsys, "book", BOOKS[2], "--sync", "on", "--json", computer=computer)  # a change answers the steps as they are then
    assert changed["start"]["on"] == 3 and [s["state"] for s in changed["start"]["steps"]] == ["done", "done", "done", "now"]
    assert changed["start"]["steps"][2]["text"] == "3 switched on so far."
    assert answer(capsys, "settings", "--set", "live=true", "--json", computer=computer)["live"] is True
    assert answer(capsys, "books", "--json", computer=computer)["start"] is None  # going live ends it
    assert answer(capsys, "status", "--json", computer=computer)["books"]["live"] is True
    assert answer(capsys, "settings", "--set", "live=false", "--json", computer=computer)["live"] is False


def test_in_server_mode_the_books_come_from_the_server_for_this_computers_reader(mac, home, server, capsys, monkeypatch):  # noqa: F811
    from cryptography.fernet import Fernet

    from lastread.engine import hardcover
    from lastread.server import accounts
    from lastread.web import covers
    from tests.test_hardcover import FakeHC

    runner.sync(mac, config.load())  # the Kobo's books, sent to the server for sam
    found = answer(capsys, "books", "--json", computer=mac)
    same_shape(found, sample("books.json"))
    assert len(found["books"]) == 9 and not found["start"]["can_go_live"] and not found["live"]
    connect = found["start"]["steps"][0]  # the connection is the server's: made on its page
    assert (connect["state"], connect["action"]) == ("now", "server_page") and connect["text"].startswith("On the server's page.")
    one, two = BOOKS[:2]

    # Covers: the server's, kept on this computer; fetched once, and only with --covers.
    srv = state.connect(os.path.join(server.data, "state.db"))
    srv.execute("update book set image_id = 'cover-' || substr(content_id, -1) where content_id in (?, ?)", (one, two))
    srv.commit()
    fetched = []
    monkeypatch.setattr(covers, "download", lambda image_id, size="thumb": fetched.append(image_id) or b"\xff\xd8jpeg")
    assert all(b["cover"] == "" for b in answer(capsys, "books", "--json", computer=mac)["books"])
    shown = [b["cover"] for b in answer(capsys, "books", "--covers", "--json", computer=mac)["books"] if b["cover"]]
    assert len(shown) == 2 and all(c.startswith(str(home / "state" / "server-covers")) and os.path.exists(c) for c in shown)
    assert len([b for b in answer(capsys, "books", "--covers", "--json", computer=mac)["books"] if b["cover"]]) == 2
    assert len(fetched) == 2  # kept: not asked for again
    large = answer(capsys, "book", one, "--large-cover", "--json", computer=mac)["large"]
    assert large.startswith(str(home / "state" / "server-covers")) and large not in shown and os.path.exists(large)
    assert answer(capsys, "book", one, "--large-cover", "--json", computer=mac)["large"] == large and len(fetched) == 3

    # Changes, as in local mode, made on the server.
    changed = answer(capsys, "book", one, "--sync", "on", "--state", "finished", "--date", "2026-10-01", "--json", computer=mac)
    same_shape(changed, sample("book.json"))
    assert changed["book"]["syncs"] and changed["book"]["state_date"] == "2026-10-01" and changed["books"]["on"] == 1
    assert changed["book"]["cover"].startswith(str(home / "state" / "server-covers"))
    assert srv.execute("select mode from book where reader='sam' and content_id=?", (one,)).fetchone()[0] == "on"
    with pytest.raises(SystemExit, match="date must be YYYY-MM-DD"):
        cli.main(["book", one, "--state", "finished", "--date", "1 Oct"], computer=mac)
    with pytest.raises(SystemExit, match="no book with the id"):
        cli.main(["book", "nothing-like-it", "--json"], computer=mac)
    with pytest.raises(SystemExit, match="holds 9 books now, not 8: nothing was changed"):
        cli.main(["books", "--sync", "on", "--filter", "all", "--expect", "8"], computer=mac)
    assert all(
        b["syncs"] for b in answer(capsys, "books", "--sync", "on", "--filter", "all", "--expect", "9", "--json", computer=mac)["books"]
    )

    # A match and going live need sam's Hardcover connection, which is on the server.
    with pytest.raises(SystemExit, match="Connect to Hardcover first"):
        cli.main(["settings", "--set", "live=true"], computer=mac)
    monkeypatch.setenv("KHS_SECRET_KEY", Fernet.generate_key().decode())
    accounts.set_token(srv, "sam", "hc-token", "sam")
    srv.execute("update book set hc_book_id=null, hc_how='none' where reader='sam' and content_id=?", (two,))
    srv.commit()
    hits = [{"book_id": 77, "title": "Made-up Book 1", "pages": 210, "authors": ["Someone"], "also": []}]
    monkeypatch.setattr(hardcover, "Client", lambda token, **kw: FakeHC(search={"Made-up": hits}))
    looked = answer(capsys, "book", two, "--search", "Made-up Book", "--json", computer=mac)["book"]
    assert looked["details"]["candidates"] == [{"id": 77, "title": "Made-up Book 1", "author": "Someone"}]
    assert (
        answer(capsys, "book", two, "--pick", "77", "--json", computer=mac)["book"]["details"]["link"] == "https://hardcover.app/id/book/77"
    )
    aside = answer(capsys, "book", two, "--not-now", "--json", computer=mac)  # the tip is put aside on the server
    assert aside["tip"] is None or aside["tip"]["id"] != two
    assert srv.execute("select count(*) from tip_aside where reader='sam' and content_id=?", (two,)).fetchone()[0] == 1
    went = answer(capsys, "settings", "--set", "live=true", "--json", computer=mac)
    assert (went["live"], went["hardcover_connected"], went["hardcover_user"]) == (True, True, "sam")
    assert answer(capsys, "books", "--json", computer=mac)["start"] is None  # going live ends it
    # Live: what waits for the reader is said instead.
    srv.execute("update book set hc_error='Hardcover refused it' where reader='sam' and content_id=?", (one,))
    srv.commit()
    needs = answer(capsys, "books", "--json", computer=mac)["needs_you"]
    assert (needs["failed"], needs["match"]) == (1, 0) and needs["text"] == "1 book could not be sent at the last sync: its row says why."
    srv.close()

    # Only this computer's token opens them: never the proxy's headers, and not a token the server does not know.
    assert server.page.get("/api/app/books").status_code == 401
    mac.set_secret(UPLOAD, "u" * 64)
    with pytest.raises(SystemExit, match="does not know this computer"):
        cli.main(["books", "--json"], computer=mac)


def test_open_at_a_book_lands_on_its_row(home, monkeypatch):
    from lastread.computer import page

    computer = FakeComputer(home / "Volumes")
    config.save(LOCAL)
    monkeypatch.setattr(page, "link", lambda: "http://127.0.0.1:5000/?k=key")
    cli.main(["open", "--book", "file:///mnt/onboard/a b.epub"], computer=computer)
    assert computer.opened == [
        "http://127.0.0.1:5000/?k=key&at=file%3A%2F%2F%2Fmnt%2Fonboard%2Fa%20b.epub&open=details#b-file%3A%2F%2F%2Fmnt%2Fonboard%2Fa%20b.epub"
    ]


def test_open_at_a_book_in_server_mode_lands_on_its_row_on_the_server(home):
    computer = FakeComputer(home / "Volumes")
    config.save(config.Config(server="https://kobo.example.org/"))
    cli.main(["open", "--book", "file:///mnt/onboard/a b.epub"], computer=computer)
    assert computer.opened == [
        "https://kobo.example.org/?at=file%3A%2F%2F%2Fmnt%2Fonboard%2Fa%20b.epub&open=details#b-file%3A%2F%2F%2Fmnt%2Fonboard%2Fa%20b.epub"
    ]


def test_doctor_answers_with_its_checks_and_says_when_something_stops_a_sync(mac, home, capsys):
    found = answer(capsys, "doctor", "--json", computer=mac, exits=None)
    same_shape(found, sample("doctor.json"))
    assert found["problems"] == 0 and {c["group"] for c in found["checks"]} >= {"This computer", "Your Kobo"}
    os.remove(home / "state" / "config.toml")
    broken = answer(capsys, "doctor", "--json", computer=mac, exits=1)
    assert broken["problems"] == 1 and broken["checks"][0]["what"] == "Setup" and broken["checks"][0]["state"] == "fail"


def test_history_answers_newest_first_and_reads_in_a_terminal(mac, home, capsys):
    assert answer(capsys, "history", "--json", computer=mac) == {"schema": 1, "syncs": []}
    runner.sync(mac, config.load(), trigger="mount")
    runner.sync(mac, config.load(), trigger="app")
    found = answer(capsys, "history", "--json", computer=mac)
    same_shape(found, sample("history.json"))
    assert [s["trigger"] for s in found["syncs"]] == ["app", "mount"]
    cli.main(["history"], computer=mac)
    text = capsys.readouterr().out
    assert "Sync now. Nothing new." in text and "Kobo plugged in. Kobo synced: 9 books updated." in text


def test_settings_answer_and_change_one_at_a_time(mac, home, capsys):
    found = answer(capsys, "settings", "--json", computer=mac)
    same_shape(found, sample("settings.json"))
    assert found["upload_token_hash"] == cli._token_hash("t" * 64) and found["settings"]["eject_after_sync"] is False
    changed = answer(capsys, "settings", "--set", "eject_after_sync=true", "--set", "verbose_log=TRUE", "--json", computer=mac)
    assert changed["settings"]["eject_after_sync"] is True and changed["settings"]["verbose_log"] is True
    assert config.load().eject_after_sync and config.load().server  # the rest stays as it was
    for wrong, said in (
        ("server=https://elsewhere.example", "cannot be set here"),
        ("eject_after_sync=yes", "true or false, not 'yes'"),
        ("eject_after_sync", "true or false, not ''"),
    ):
        with pytest.raises(SystemExit) as refused:
            cli.main(["settings", "--set", wrong], computer=mac)
        assert said in str(refused.value.code)
    assert config.load().server and config.load().eject_after_sync
    os.remove(home / "state" / "config.toml")
    with pytest.raises(SystemExit, match="not set up yet"):
        cli.main(["settings", "--set", "eject_after_sync=true"], computer=mac)


def test_a_sync_with_steps_says_each_step_then_the_outcome(mac, home, capsys):
    cli.main(["sync", "--trigger", "app", "--steps"], computer=mac)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    wanted = [json.loads(line) for line in (SAMPLES / "steps.jsonl").read_text().splitlines()]
    for line in lines[:-1]:
        same_shape(line, wanted[0], "step")
    same_shape(lines[-1], wanted[-1], "done")
    assert [line["step"] for line in lines[:-1]][:1] == ["Kobo"] and lines[-1]["done"] == {
        "ok": True,
        "title": "Kobo synced",
        "message": "9 books updated.",
        "finished": [],  # in server mode the server marks books Read, after the upload: nothing to tell here
    }
    assert "Made-up Book" not in json.dumps(lines)  # no book named: the window shows steps, not titles (a finished one aside)


def test_a_window_closed_during_a_sync_with_steps_lets_the_sync_finish(mac, home, monkeypatch):
    real, lines, quieted = cli._json, [], []

    def window_gone_after_the_first_line(data):
        lines.append(data)
        if len(lines) >= 2:
            raise BrokenPipeError(32, "Broken pipe")
        real(data)

    monkeypatch.setattr(cli, "_json", window_gone_after_the_first_line)
    monkeypatch.setattr(cli, "_stdout_gone", lambda: quieted.append(True))
    cli.main(["sync", "--trigger", "app", "--steps"], computer=mac)
    assert len(lines) == 2 and quieted == [True]  # nothing more written to the dead pipe
    last = history.syncs()[0]  # newest first
    assert last["ok"] and last["message"] == "9 books updated."


def test_a_typo_in_config_toml_is_said_where_it_is_and_not_a_traceback(home, capsys):
    mac = FakeComputer(home / "Volumes")
    config.save(LOCAL)
    path = home / "state" / "config.toml"
    path.write_text('verbose_log = false\nserver = "https://x\n')
    said = f"lastread: {path} cannot be read, line 2: "
    for args in (["status", "--json"], ["settings", "--json"], ["to-kobo", "--json"]):
        with pytest.raises(SystemExit) as stopped:
            cli.main(args, computer=mac)
        assert str(stopped.value.code).startswith(said) and str(stopped.value.code).endswith(
            ". Correct it, or delete it and set up again."
        ), args
    # The doctor names it as its one check; a sync started by the plug-in says it in its notification.
    with pytest.raises(SystemExit):
        cli.main(["doctor", "--json"], computer=mac)
    checks = json.loads(capsys.readouterr().out)["checks"]
    assert [(c["what"], c["state"]) for c in checks] == [("Setup", "fail")] and str(path) in checks[0]["found"]
    out = runner.sync(mac, trigger="mount")
    assert (out.ok, out.title) == (False, "Kobo sync failed") and out.message.startswith(f"{path} cannot be read, line 2")
    cli.main(["history", "--json"], computer=mac)  # what does not need the settings still answers
    cli.main(["uninstall"], computer=mac)  # and the tool can still be taken off the computer


def test_asking_before_the_first_sync_makes_no_database(home, capsys):
    mac = FakeComputer(home / "Volumes")
    config.save(LOCAL)
    for args in (["settings", "--json"], ["status", "--json"], ["status"], ["history", "--json"], ["doctor", "--json"]):
        with contextlib.suppress(SystemExit):
            cli.main(args, computer=mac)
        assert "state.db" not in os.listdir(home / "state"), args
    answers = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert answers[0]["live"] is False and answers[1]["books"] is None  # settings, then status


# ---------- what Settings changes ----------
def test_setup_with_check_asks_the_server_first_and_changes_nothing_when_it_does_not_answer(home, server, capsys):  # noqa: F811
    computer = FakeComputer(home / "Volumes")
    config.save(config.Config())  # local mode, about to switch
    for wrong, why in (
        (server.url + "/not-here", "answered 404"),  # a typo in the path: something answers, but not as the tool would
        ("http://127.0.0.1:9", "Could not reach"),
    ):
        with pytest.raises(SystemExit) as refused:
            cli.main(["setup", "--server", wrong, "--check", "--no-trigger"], computer=computer)
        assert why in str(refused.value) and str(refused.value).endswith("Nothing was changed.")
        assert config.load().mode == "local" and not computer.secret(UPLOAD)

    cli.main(["setup", "--server", server.url, "--check", "--no-trigger"], computer=computer)
    assert config.load().server == server.url
    assert "Paste this computer's hash" in capsys.readouterr().out  # the server does not know it yet

    register(server, computer, computer.secret(UPLOAD))
    cli.main(["setup", "--server", server.url, "--check", "--no-trigger"], computer=computer)
    assert "knows this computer already" in capsys.readouterr().out
    cli.main(["setup", "--new-token", "--check", "--no-trigger"], computer=computer)
    assert "Paste this computer's hash" in capsys.readouterr().out  # a new token is a new device to the server


@contextlib.contextmanager
def another_server():
    """A server that knows nobody, and keeps what it was sent as a token."""
    seen = []

    class Stranger(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            self.send_response(401)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Stranger)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}", seen
    finally:
        srv.shutdown()
        srv.server_close()


def test_an_upload_token_never_goes_to_another_server_than_its_own(home, server, capsys):  # noqa: F811
    computer = FakeComputer(home / "Volumes")
    setup = lambda *args: cli.main(["setup", *args, "--no-trigger"], computer=computer)  # noqa: E731
    setup("--server", server.url)
    first = computer.secret(UPLOAD)
    setup("--server", server.url + "/")  # the same server: the same token
    assert computer.secret(UPLOAD) == first
    with another_server() as (other, seen):
        setup("--server", other, "--check")
        second = computer.secret(UPLOAD)
        assert second != first and seen == ["Bearer " + second]  # asked with the token it will get
        assert config.load().server == other
        assert "the one before was for another server" in " ".join(capsys.readouterr().out.split())
        # By way of local mode, and without asking first.
        setup("--local")
        setup("--server", server.url)
        assert computer.secret(UPLOAD) not in (first, second) and len(seen) == 1
    # A server that does not answer changes nothing: not the server, not the token.
    kept = computer.secret(UPLOAD)
    with pytest.raises(SystemExit, match="Nothing was changed"):
        setup("--server", "http://127.0.0.1:9", "--check")
    assert (config.load().server, computer.secret(UPLOAD)) == (server.url, kept)


def test_a_server_over_plain_http_is_refused(home):
    computer = FakeComputer(home / "Volumes")
    config.save(config.Config())
    for plain in ("http://kobo.example.org", "HTTP://kobo.example.org", "http://198.51.100.5:3012", "https://", "kobo.example.org"):
        for check in ([], ["--check"]):
            with pytest.raises(SystemExit, match="starts with https://"):
                cli.main(["setup", "--server", plain, "--no-trigger", *check], computer=computer)
        assert config.load().mode == "local" and not computer.secret(UPLOAD)


def test_nothing_is_sent_to_a_plain_http_server_set_up_before_it_was_refused(home):
    plug_in(home)
    computer = FakeComputer(home / "Volumes")
    computer.set_secret(UPLOAD, "t" * 64)
    config.save(config.Config(server="http://kobo.example.org"))
    sent = []
    out = runner.sync(computer, config.load(), opener=lambda *a, **kw: sent.append(a))
    assert not out.ok and "https" in out.message and "lastread setup" in out.message and sent == []


# ---------- to-kobo ----------
def test_to_kobo_answers_the_shape_the_app_reads_and_asks_before_many(home, capsys):
    from tests.test_tokobo import a_book

    kobo(home)
    computer = FakeComputer(home / "Volumes")
    config.save(LOCAL)
    found = answer(capsys, "to-kobo", "--json", computer=computer)
    same_shape(found, sample("tokobo.json"))
    assert (found["folder"], found["saved"], found["too_many"]) == ("", False, 0)

    books = home / "Books"
    a_book(books / "One.epub", "One")
    a_book(books / "Locked.epub", "Locked", {"META-INF/rights.xml": "<rights/>"})
    found = answer(capsys, "to-kobo", str(books), "--json", computer=computer)
    assert (found["folder"], found["saved"], found["waiting"], found["books"]) == (str(books), True, 2, 2)
    runner.sync(computer, config.load())
    found = answer(capsys, "to-kobo", "--json", computer=computer)
    same_shape(found, sample("tokobo.json"))
    assert found["waiting"] == 0 and [r["name"] for r in found["refused"]] == ["Locked.epub"]
    assert {b["name"]: b["kobo"] for b in found["list"]} == {"Locked.epub": "refused", "One.epub": "on"}

    # Too many at once: an answer for the app to ask about, and nothing changed until --yes.
    many = home / "Many"
    for n in range(found["many"] + 1):
        a_book(many / f"Book {n:02d}.epub", f"Many {n}")
    found = answer(capsys, "to-kobo", str(many), "--json", computer=computer)
    assert (found["saved"], found["too_many"], found["folder"]) == (False, found["many"] + 1, str(books))
    found = answer(capsys, "to-kobo", str(many), "--yes", "--json", computer=computer)
    assert (found["saved"], found["folder"]) == (True, str(many))
    # A folder that is no folder is refused, also as JSON: the app shows what it says.
    with pytest.raises(SystemExit, match="is not a folder"):
        cli.main(["to-kobo", str(home / "nowhere"), "--json"], computer=computer)
