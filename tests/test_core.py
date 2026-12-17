import json
import sqlite3

import pytest

from lastread.engine import kobo_db, state
from lastread.engine.plan import action


def words(row) -> str:
    """What the next sync does for a book, in words; "" for nothing."""
    a = action(row)
    return a.text if a else ""


def matched(st, *cids):
    for n, c in enumerate(cids, 1):  # each its own book on Hardcover
        st.execute("update book set hc_how='isbn', hc_book_id=?, hc_pages=300 where content_id=?", (n, c))
    st.commit()


def make_kobo(path, books, events, with_user=False, audio=()):
    """audio: the ids of the books that are audiobooks. Given, the database has the two columns that
    say so; without it, it is one from a computer on a version that did not upload them."""
    c = sqlite3.connect(path)
    c.execute("""create table content (ContentID text, ContentType int, Title text, Attribution text, ISBN text,
                 ___PercentRead int, ReadStatus int, DateLastRead text, TimeSpentReading int,
                 LastTimeFinishedReading text)""")
    c.execute("create table Event (EventType int, FirstOccurrence text, LastOccurrence text, EventCount int, ContentID text)")
    if with_user:
        c.execute("create table user (UserID text, AuthToken text)")
    for b in books:
        c.execute("insert into content values (?,6,?,?,?,?,?,?,?,?)", (tuple(b) + ("",))[:9])
    c.execute("insert into content values ('chapter-1',9,'ch','','',0,0,'',0,'')")  # not a book
    if audio:
        c.execute("alter table content add column MimeType text default 'application/x-kobo-epub+zip'")
        c.execute("alter table content add column Duration int default 0")
        for cid in audio:
            c.execute("update content set MimeType='application/octet-stream', Duration=36000 where ContentID=?", (cid,))
    for cid, first in events:
        c.execute("insert into Event values (3,?,?,1,?)", (first, first, cid))
    c.commit()
    c.close()


OLD = ("old", "Old Finished", "A", "111", 100, 2, "2021-05-01T10:00:00Z", 36000)
FAMILY = ("fam", "Family Reading", "B", "222", 40, 1, "2026-09-20T10:00:00Z", 7200)
MINE = ("mine", "Mine Now", "C", "333", 10, 1, "2026-09-29T10:00:00Z", 600)
UNTOUCHED = ("never", "Never Opened", "D", "444", 0, 0, "", 0)


def test_refuses_tokens_and_non_kobo(tmp_path):
    p = tmp_path / "k.sqlite"
    make_kobo(p, [OLD], [], with_user=True)
    with pytest.raises(kobo_db.ContainsKoboTokens):
        kobo_db.open_db(str(p))
    kobo_db.open_db(str(p), allow_user_table=True)  # explicit local import is allowed
    junk = tmp_path / "junk.sqlite"
    sqlite3.connect(junk).execute("create table x (a)").connection.commit()
    with pytest.raises(kobo_db.NotAKoboDatabase):
        kobo_db.open_db(str(junk))


def test_reads_books_and_device_events(tmp_path):
    p = tmp_path / "k.sqlite"
    make_kobo(p, [OLD, MINE, UNTOUCHED], [("mine", "2026-09-29T09:00:00.000")])
    books = {b.content_id: b for b in kobo_db.read_books(kobo_db.open_db(str(p)))}
    assert set(books) == {"old", "mine", "never"}  # chapter rows excluded
    assert books["mine"].first_event.startswith("2026-09-29")
    assert books["old"].first_event == ""


def test_history_off_then_new_books_auto(tmp_path):
    k = tmp_path / "k.sqlite"
    make_kobo(k, [OLD, FAMILY, MINE, UNTOUCHED], [("mine", "2026-09-05T09:00:00")])
    st = state.connect(str(tmp_path / "state.db"))
    r = state.import_books(st, "robin", "kobo1", kobo_db.read_books(kobo_db.open_db(str(k))))
    assert r["first_import"] and r["new_auto"] == 0
    rows = {x["content_id"]: x for x in st.execute("select * from book")}
    assert "never" not in rows  # untouched books are not tracked
    assert all(x["history"] == 1 and x["mode"] == "off" for x in rows.values())
    assert not any(state.syncs(x) for x in rows.values())

    # A book first opened on this device after the first import -> new, auto-on.
    k2 = tmp_path / "k2.sqlite"
    newbook = ("new", "New Book", "E", "555", 3, 1, "2099-01-01T10:00:00Z", 300)
    make_kobo(k2, [OLD, FAMILY, MINE, newbook], [("mine", "2026-09-05T09:00:00"), ("new", "2099-01-01T09:00:00")])
    r2 = state.import_books(st, "robin", "kobo1", kobo_db.read_books(kobo_db.open_db(str(k2))))
    assert r2["new_auto"] == 1
    new = st.execute("select * from book where content_id='new'").fetchone()
    assert new["history"] == 0 and new["mode"] == "auto" and state.syncs(new)
    assert new["first_seen_reading"]  # start date known for new books


def test_modes_and_dry_run_actions(tmp_path):
    k = tmp_path / "k.sqlite"
    make_kobo(k, [OLD, MINE], [])
    st = state.connect(str(tmp_path / "state.db"))
    state.import_books(st, "robin", "kobo1", kobo_db.read_books(kobo_db.open_db(str(k))))
    assert state.set_mode(st, "robin", ["old", "mine"], "on") == 2
    matched(st, "old", "mine")
    rows = {x["content_id"]: x for x in st.execute("select * from book")}
    assert words(rows["old"]) == "mark Read, finished 2021-05-01"
    assert words(rows["mine"]) == "mark Currently reading, 10%"  # history: no start date
    st.execute("update book set last_sent=? where content_id='mine'", (json.dumps({"status": "reading", "progress": 10}),))
    st.commit()
    assert words(st.execute("select * from book where content_id='mine'").fetchone()) == ""
    with pytest.raises(ValueError):
        state.set_mode(st, "robin", ["old"], "maybe")
    assert state.set_mode(st, "someone-else", ["old"], "off") == 0  # readers only touch their own rows


def test_what_the_next_sync_does_is_a_kind_and_its_words(tmp_path):
    """The page, the app and the notifications go by the kind; the words are only shown."""
    k = tmp_path / "k.sqlite"
    make_kobo(k, [MINE], [])
    st = state.connect(str(tmp_path / "state.db"))
    state.import_books(st, "robin", "kobo1", kobo_db.read_books(kobo_db.open_db(str(k))))
    state.set_mode(st, "robin", ["mine"], "on")

    def kind(**kw):
        for column, value in kw.items():
            st.execute(f"update book set {column}=?", (value,))
        st.commit()
        a = action(st.execute("select * from book").fetchone())
        return a and a.kind

    assert kind() == "match_pending" and kind(hc_how="uncertain") == "needs_match" and kind(hc_how="none") == "needs_match"
    assert kind(hc_book_id=100) == "reading" and kind(state="want") == "want" and kind(state="dnf") == "dnf"
    assert kind(state="finished", state_date="2026-09-30") == "read" and kind(state="rereading") == "reread"
    shelf = {"user_book_id": 7, "status": "reading", "progress": 4, "edition_id": 5}
    assert kind(state="kobo", last_sent=json.dumps(shelf), hc_edition_id=5) == "progress"
    assert kind(last_sent=json.dumps({**shelf, "progress": 10})) is None and kind(hc_edition_id=6) == "edition"
    read = {**shelf, "status": "read", "finished": "2026-09-29"}
    assert kind(state="finished", last_sent=json.dumps(read)) == "finish_date"
    assert kind(mode="off") is None


REOPENED = ("reo", "Reopened After Finishing", "F", "666", 46, 1, "2026-09-28T10:00:00Z", 9000, "2024-07-30T20:00:00Z")


def test_finished_rule_and_state_override(tmp_path):
    k = tmp_path / "k.sqlite"
    make_kobo(k, [REOPENED, MINE], [])
    st = state.connect(str(tmp_path / "state.db"))
    state.import_books(st, "robin", "kobo1", kobo_db.read_books(kobo_db.open_db(str(k))))
    state.set_mode(st, "robin", ["reo", "mine"], "on")
    matched(st, "reo", "mine")

    def get(cid):
        return st.execute("select * from book where content_id=?", (cid,)).fetchone()

    # Reopened at 46%, but finished before: still Read on the old date.
    assert words(get("reo")) == "mark Read, finished 2024-07-30"
    # A real re-read.
    state.set_state(st, "robin", "reo", "rereading", "2026-09-28")
    assert words(get("reo")) == "start a re-read, 46%, started 2026-09-28"
    # Pin an unfinished book as finished with a date.
    state.set_state(st, "robin", "mine", "finished", "2026-09-30")
    assert words(get("mine")) == "mark Read, finished 2026-09-30"
    for not_a_day in ("30-09-2026", "abcd-ef-gh", "2026-02-30", "2026-13-01", "2026-1-011", "20260930"):
        with pytest.raises(ValueError, match="date must be YYYY-MM-DD"):
            state.set_state(st, "robin", "mine", "finished", not_a_day)
    assert get("mine")["state_date"] == "2026-09-30"  # as it was
    with pytest.raises(ValueError):
        state.set_state(st, "robin", "mine", "done")


def test_which_books_sync_is_said_the_same_in_python_and_in_sql(tmp_path):
    st = state.connect(str(tmp_path / "state.db"))
    for mode in state.MODES:
        for history in (0, 1):
            row = st.execute(
                f"select ? as mode, ? as history, {state.SYNCS} as sql from (select ? as mode, ? as history)", (mode, history) * 2
            )
            row = row.fetchone()
            assert bool(row["sql"]) is state.syncs(row), (mode, history)


def test_the_date_of_one_state_is_not_taken_for_another(tmp_path):
    k = tmp_path / "k.sqlite"
    make_kobo(k, [REOPENED], [])
    st = state.connect(str(tmp_path / "state.db"))
    state.import_books(st, "robin", "kobo1", kobo_db.read_books(kobo_db.open_db(str(k))))
    state.set_mode(st, "robin", ["reo"], "on")
    matched(st, "reo")

    def get():
        return st.execute("select * from book where content_id='reo'").fetchone()

    # Pinned as finished on a day, years ago. Set to Rereading, the page's date field still holds that day
    # and sends it along: it is the day the book was finished, not the day the re-read began.
    state.set_state(st, "robin", "reo", "finished", "2007-09-13")
    state.set_state(st, "robin", "reo", "rereading", "2007-09-13")
    assert (get()["state"], get()["state_date"]) == ("rereading", None)
    assert words(get()) == "start a re-read, 46%"
    # A day given for the State as it is now is taken, also that same day.
    state.set_state(st, "robin", "reo", "rereading", "2007-09-13")
    assert get()["state_date"] == "2007-09-13"
    state.set_state(st, "robin", "reo", "rereading", "2026-10-01")
    assert words(get()) == "start a re-read, 46%, started 2026-10-01"
    # The other way round: the day a re-read began is not the day the book was finished. The Kobo's own day stands.
    state.set_state(st, "robin", "reo", "finished", "2026-10-01")
    assert (get()["state"], get()["state_date"]) == ("finished", None) and words(get()) == "mark Read, finished 2024-07-30"
    # Another day than the one before is the reader's own, at once.
    state.set_state(st, "robin", "reo", "rereading", "2026-11-01")
    assert get()["state_date"] == "2026-11-01"


def test_old_state_db_gets_new_columns(tmp_path):
    p = str(tmp_path / "state.db")
    c = sqlite3.connect(p)
    c.executescript(state.SCHEMA.replace("  finished_at text, state text not null default 'kobo', state_date text,\n", ""))
    c.close()
    cols = {r[1] for r in state.connect(p).execute("pragma table_info(book)")}
    assert {"finished_at", "state", "state_date"} <= cols


def test_today_and_shown_times_follow_the_time_zone_setting_else_the_computer(monkeypatch):
    from datetime import datetime

    from lastread.web import fmt

    monkeypatch.setenv("TZ", "Pacific/Kiritimati")  # 14 hours ahead of UTC
    ahead = state.local_day()
    monkeypatch.setenv("TZ", "Pacific/Pago_Pago")  # 11 hours behind: never the same date
    assert state.local_day() < ahead
    monkeypatch.delenv("TZ")
    import zoneinfo

    def no_zone_by_name(name):
        raise AssertionError(f"a time zone was built in: {name}")

    with monkeypatch.context() as m:  # without the setting no zone is named: the computer's own is used
        m.setattr(zoneinfo, "ZoneInfo", no_zone_by_name)
        assert state.local_day() == datetime.now().astimezone().strftime("%Y-%m-%d")
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    assert fmt.fmt_dt("2026-09-30T10:24:00Z") == "30 Sep 2026, 19:24"
    monkeypatch.delenv("TZ")
    assert state.local_tz() is None and fmt.fmt_dt("2026-09-30T10:24:00Z")


def test_a_column_another_process_added_in_the_same_instant_is_no_failure(tmp_path, monkeypatch):
    path = str(tmp_path / "state.db")
    state.connect(path).close()
    old = sqlite3.connect(path)  # a state.db from before the release that added hc_looked
    old.execute("alter table book drop column hc_looked")
    old.commit()
    old.close()
    real = state._add_column

    def raced(con, table, col, decl):
        other = sqlite3.connect(path)  # the other process, between the look and the alter
        other.execute(f"alter table {table} add column {col} {decl}")
        other.commit()
        other.close()
        real(con, table, col, decl)

    monkeypatch.setattr(state, "_add_column", raced)
    con = state.connect(path)
    assert "hc_looked" in {r[1] for r in con.execute("pragma table_info(book)")}
