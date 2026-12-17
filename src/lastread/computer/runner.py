"""One sync, start to finish (docs/local-mode.md, "A sync, step by step").

Both modes copy the Kobo's database to a temporary folder first and keep
the collection on the Kobo at the end. In between, server mode sends the
server only what it reads; local mode imports the books here and runs the
same engine the server runs, with the Hardcover token from this computer's
secret store."""

from __future__ import annotations

import fcntl
import getpass
import gzip
import hashlib
import logging
import os
import shutil
import tempfile
import time
from dataclasses import dataclass, field, replace
from datetime import datetime

from .. import ISSUES, __version__, logs
from ..engine import collection, epub, export, files, hardcover, job, kobo_db, state, tokobo
from ..server import accounts, stats
from ..term import FAIL, NOTE, OK, WARN, Row, plural
from . import config, history, kobos, page, remote, webhook
from .platform import KOBO_DB, UPLOAD, WEBHOOK, Computer

NAME = "Lastread"
FAILED = "Kobo sync failed"
NOT_REACHED = "Hardcover not reached"  # the Kobo was read, the sync to Hardcover did not run to its end
ASKS = "Is this Kobo yours?"  # in place of a sync: a Kobo this computer has not met (W2)
CLICKED = "app"  # the trigger of Sync now in the Mac app: someone is waiting for an answer
LOG_FILE = "agent.log"
LOCK = "sync.lock"
IMPORTED, UPLOADED = "last-import.sha256", "last-upload.sha256"  # the Kobo as the last sync of each mode left it
WAITING = "kobo-plugged-in"  # left by a sync that found a Kobo while another sync ran: that one reads it before it ends (F4)
RUNNING = "sync.running"  # what started the sync that runs now; there only while it runs, which the Mac app's window notices
log = logging.getLogger(__name__)

GONE = kobo_db.GONE  # what reading a file says when the device under it went away
DAMAGED = (
    "The Kobo's database could not be read: it is damaged, or the Kobo was still writing it. Unplug the Kobo, let it "
    "start, and plug it in again."
)


@dataclass
class Outcome:
    """What a sync has to say. title and message are the notification. The
    rest is for someone watching a run by hand: the steps were told as they
    happened (on_step), and these come at the end."""

    ok: bool
    title: str = NAME
    message: str = ""  # "" = nothing worth telling
    about: str = "Sync"  # what a failure is about: the label of its line
    books: list = field(default_factory=list)  # what went, or would go, to Hardcover (job.run)
    live: bool = False
    closing: str = ""  # the last word: eject, or safe to unplug
    finished: list = field(default_factory=list)  # books this sync marked Read on Hardcover, each {"title", "cover"}
    shown: bool = False  # a failure that was told as a step already: someone watching has seen it


def unreadable(computer: Computer, ex: OSError, by_hand: bool) -> str:
    """Why the Kobo's database could not be read or copied, and what to do
    about it. Nothing has been written to the Kobo at that point."""
    if isinstance(ex, PermissionError):
        return computer.cannot_read(by_hand)
    if ex.errno in GONE:
        return "The Kobo was unplugged during the sync. Nothing on it was changed. Plug it in again."
    more = "" if computer.in_app else "; `lastread doctor` shows more"  # the app's window shows its checks already
    return f"The Kobo's database could not be read ({ex.strerror or ex}). Plug the Kobo in again{more}."


def damaged(computer: Computer) -> str:
    return DAMAGED if computer.in_app else f"{DAMAGED} If it stays, `lastread doctor` shows more."


def remember(out: Outcome) -> Outcome:
    """Keep the last thing told, for the small app that shows it on a click."""
    if out.message:
        path = os.path.join(config.state_dir(), "last-message.txt")
        try:  # after the sync's own guard: a full disk here must not undo what the sync did
            files.replace(path, f"{out.title}\n{out.message}\n\n{datetime.now():%-d %b %Y, %H:%M}\n")
        except OSError as ex:
            log.warning("could not keep the last message: %s", ex)
    return out


def fingerprint(db: str) -> str:
    """SHA-256 of the Kobo's database as it is on the device (with its
    write-ahead log, if the Kobo left one)."""
    h = hashlib.sha256()
    wal = db + "-wal"
    for path in [db] + ([wal] if os.path.exists(wal) and os.path.getsize(wal) else []):
        with open(path, "rb") as fh:
            while chunk := fh.read(1 << 20):
                h.update(chunk)
    return h.hexdigest()


def copy_database(db: str, folder: str) -> str:
    """A private copy to read from (with the write-ahead log, if the Kobo
    left one). The caller deletes the folder."""
    dst = os.path.join(folder, "KoboReader.sqlite")
    shutil.copyfile(db, dst)
    if os.path.exists(db + "-wal") and os.path.getsize(db + "-wal"):
        shutil.copyfile(db + "-wal", dst + "-wal")
    return dst


def sync(
    computer: Computer,
    cfg: config.Config | None = None,
    opener=None,
    trigger: str = "",
    hardcover_client=None,
    verbose: bool = False,
    on_step=None,
) -> Outcome:
    """trigger "mount": started because some volume was mounted, so without
    a Kobo there is nothing to do. trigger "app": Sync now in the Mac app,
    which always gets an answer, also when there is nothing to tell. verbose: this run logs every book, and
    shows the log while it runs. on_step: called with a term.Row as each
    step finishes, for a terminal that is watching. opener and
    hardcover_client let tests stand in for the network."""
    step = on_step or (lambda row: None)
    state_dir = config.state_dir()
    config.private(state_dir)
    try:
        cfg = cfg or config.load()
    except config.Broken as ex:  # said in the notification, as any setup problem is
        logs.to_file(os.path.join(state_dir, LOG_FILE), verbose=verbose, echo=verbose)
        log.error("settings not read: %s", ex)
        return Outcome(False, FAILED, str(ex), about="Setup")
    logs.to_file(os.path.join(state_dir, LOG_FILE), verbose=verbose or cfg.verbose_log, echo=verbose)
    if not cfg.server and not cfg.set_up:
        how = "open Lastread and choose Set up" if computer.in_app else "run `lastread setup`"
        return Outcome(False, message=f"Not set up yet: {how}.")
    mount = computer.find_kobo()
    left_alone = False
    if mount:  # whose it is, before anything is read from it (W2, W3)
        left_alone, asked = _not_the_readers(computer, state_dir, mount, step)
        if asked:
            return asked
        if left_alone:
            mount = None
    if not mount and (cfg.server or trigger == "mount"):
        if left_alone:
            if trigger == CLICKED:
                return Outcome(True, message="The Kobo that is plugged in is not yours: it is left alone.")
            return Outcome(True)
        step(Row(NOTE, "Kobo", "No Kobo found: plug it in and tap Connect on the Kobo."))
        if trigger == CLICKED:
            return Outcome(True, message="No Kobo found: plug it in and tap Connect on the Kobo.")
        return Outcome(True)  # every volume that mounts starts us; most are not a Kobo
    lock = open(os.path.join(state_dir, LOCK), "w")  # noqa: SIM115 (held until the end)
    marker = os.path.join(state_dir, RUNNING)
    held = False
    try:
        if not _take(lock):
            if mount:  # the sync that runs may have started without this Kobo, or before it was read on: it looks again
                _leave_word(state_dir)
            step(Row(NOTE, "Sync", "Another sync is running; it carries on" + (" and reads this Kobo before it ends." if mount else ".")))
            if trigger == CLICKED:
                return Outcome(True, message="A sync is already running. It says so when it is done.")
            return Outcome(True)  # a sync is already running; it wins
        held = True
        _plugged_in_meanwhile(computer, cfg, state_dir, mount)  # word left before this sync began: it has looked for the Kobo itself
        with open(marker, "w") as fh:
            fh.write(trigger or "hand")
        log.debug("sync started (%s), Kobo: %s", f"by {trigger}" if trigger else "by hand", _describe(mount))

        def one(mount: str | None, started_by: str) -> Outcome:
            try:
                if cfg.server:
                    out = _sync_to_server(computer, cfg, mount, state_dir, opener, step=step)
                else:
                    out = _sync_here(computer, cfg, mount, state_dir, hardcover_client, step=step)
            except Unreadable as ex:
                out = Outcome(False, message=unreadable(computer, ex.why, by_hand=not trigger), about="Kobo")
            except kobo_db.NotAKoboDatabase as ex:
                log.error("not a Kobo database: %s", ex)
                out = Outcome(False, FAILED, damaged(computer), about="Kobo")
            except Exception as ex:  # nothing this tool knows what to say about
                log.exception("sync stopped by something unexpected")
                out = Outcome(
                    False,
                    FAILED,
                    f"Something went wrong that this tool did not expect ({ex.__class__.__name__}). The details are in "
                    f"{os.path.join(state_dir, LOG_FILE)}. Please report it: {ISSUES}",
                )
            if out.message:
                log.log(logging.INFO if out.ok else logging.ERROR, "said: %s: %s", out.title, out.message)
            out = remember(out)
            history.record(out.ok, out.title, out.message, started_by)
            return out

        out = one(mount, trigger)
        # A Kobo plugged in while this ran: the sync it started left word and went (F4). Once: what is
        # plugged in during the second look waits for the next sync.
        if later := _plugged_in_meanwhile(computer, cfg, state_dir, mount):
            left_alone, asked = _not_the_readers(computer, state_dir, later, step)
            if asked:
                out = _both(out, asked)
            elif not left_alone:
                log.info("a Kobo was plugged in while this sync ran: it is read now")
                step(Row(NOTE, "Kobo", "Plugged in while this sync ran: it is read now"))
                mount, out = later, _both(out, one(later, "mount"))
        if trigger == CLICKED and not out.message:  # an answer, but not one to keep over the last real news
            out = replace(out, message="Nothing new since the last sync." if mount else "No Kobo plugged in, and nothing else to do.")
        return out
    finally:
        if held:
            try:
                os.unlink(marker)
            except FileNotFoundError:
                pass
        lock.close()


def _not_the_readers(computer: Computer, state_dir: str, mount: str, step) -> tuple[bool, Outcome | None]:
    """(left alone, the question to ask instead of a sync) for the Kobo at
    `mount`. A Kobo the reader said is someone else's is left alone, as if
    none were plugged in (W3). One this computer has not met is not read
    either: the sync ends with the question whose it is (W2). The reader's
    own: (False, None)."""
    dev = kobo_db.device(mount)
    found = kobos.meet(state_dir, dev)
    if found == kobos.OTHER:
        log.info("the Kobo plugged in (%s) is not the reader's: left alone", dev.name)
        step(Row(NOTE, "Kobo", "Not yours: left alone. Nothing is read from it or written to it."))
        return True, None
    if found == kobos.UNKNOWN:
        log.info("a Kobo this computer has not met (%s): not read until the reader says whose it is", dev.name)
        message = kobos.question(dev, computer.in_app)
        step(Row(WARN, "Kobo", message))
        return False, Outcome(False, ASKS, message, about="Kobo", shown=True)
    return False, None


def _leave_word(state_dir: str) -> None:
    try:
        with open(os.path.join(state_dir, WAITING), "w"):
            pass
    except OSError as ex:  # then the Kobo waits for the next plug-in, as it did before
        log.info("no word left for the sync that runs: %s", ex)


def _plugged_in_meanwhile(computer: Computer, cfg: config.Config, state_dir: str, read: str | None) -> str | None:
    """The Kobo to read after all: word was left that one was plugged in, and
    it is not the Kobo this sync read, as it read it. The word is gone after."""
    try:
        os.unlink(os.path.join(state_dir, WAITING))
    except FileNotFoundError:
        return None
    mount = computer.find_kobo()
    if not mount or mount != read:
        return mount
    try:  # the same Kobo: only when it has changed since (unplugged, read on, plugged in again)
        with open(os.path.join(state_dir, UPLOADED if cfg.server else IMPORTED)) as fh:
            seen = fh.read().split()[:1]
        return None if seen == [fingerprint(os.path.join(mount, KOBO_DB))] else mount
    except OSError:
        return mount


def _both(first: Outcome, second: Outcome) -> Outcome:
    """Two looks of one sync, as one answer: what the second found, after
    what the first had to say when it went well. Each is in the history."""
    before = first.message.removesuffix(first.closing).strip() if first.ok else ""
    return replace(
        second,
        message=f"{before} {second.message}".strip(),
        books=[*first.books, *second.books],
        finished=[*first.finished, *second.finished],
    )


LOCK_TRIES = 5  # running() holds the lock for a moment to look: that is not another sync


def _take(lock) -> bool:
    """The sync lock, unless another sync holds it: tried a few times over half
    a second, since `status --json` (asked every few seconds by the Mac app)
    takes it for an instant to see whether a sync runs."""
    for i in range(LOCK_TRIES):
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if i < LOCK_TRIES - 1:
                time.sleep(0.1)
    return False


def running() -> str:
    """What started the sync that is running now ("mount", "app", "hand"),
    or "" when none is. The lock says whether one runs, so a marker left by
    a sync that was killed says nothing."""
    state_dir = config.state_dir()
    try:
        lock = open(os.path.join(state_dir, LOCK))  # noqa: SIM115
    except FileNotFoundError:
        return ""
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                with open(os.path.join(state_dir, RUNNING)) as fh:
                    return fh.read().strip() or "hand"
            except FileNotFoundError:
                return "hand"
        return ""


def _describe(mount: str | None) -> str:
    if not mount:
        return "none"
    dev = kobo_db.device(mount)
    return ", ".join(x for x in (mount, dev.model, f"software {dev.software}" if dev.software else "") if x)


def _model(mount: str) -> str:
    return kobo_db.device(mount).model or "Kobo"


def _finish(
    computer: Computer, cfg: config.Config, mount: str | None, said: list[str], wrote: bool, hardcover_failed: bool = False
) -> Outcome:
    """hardcover_failed: the Kobo's half is done and kept, the sync to Hardcover
    could not start or stopped (F2, F8). That is a sync that failed, for the
    notification, the history and whoever runs this from a script."""
    closing = ""
    if mount and (said or wrote) and cfg.eject_after_sync:
        closing = "Ejected: safe to unplug." if computer.eject(mount) else "Could not eject; eject before unplugging."
    elif wrote:
        closing = "Eject before unplugging."
    message = " ".join([*said, closing] if closing else said)
    if hardcover_failed:
        return Outcome(
            False, f"Kobo read, {NOT_REACHED}" if mount else NOT_REACHED, message, about="Hardcover", closing=closing, shown=True
        )
    return Outcome(True, "Kobo synced", message, closing=closing)


def _collection_step(step, name: str, told: list[str], what: str = "Collection") -> None:
    """The collection's line for a terminal, from what the notification says about it."""
    if not told:
        step(Row(OK, what, f"'{name}' is up to date") if name else Row(NOTE, what, "None wanted: nothing is written to the Kobo"))
        return
    text = " ".join(t.removeprefix("Collection ") for t in told)
    step(Row(WARN if "not updated" in text else OK, what, text[:1].upper() + text[1:]))


COLLECTION_DIR = "collection"  # the synced books' collection: its remembered id and backups
FOLDER_COLLECTION_DIR = "collection-folder"  # the EPUB folder's own collection (rule P8): the same, apart


def _keep_collection(
    db: str, copy: str, name: str, ids: list[str], state_dir: str, cfg: config.Config, said: list[str], where: str = COLLECTION_DIR
) -> bool:
    """The collection on the Kobo, through the one module that writes to it:
    the one named `name` holds exactly `ids`; one made earlier under another
    name goes ("" = no collection wanted at all). `where` is the folder that
    remembers which collections are this one's. True when it wrote."""
    where = os.path.join(state_dir, where)
    try:
        if name:
            r = collection.apply(db, name, ids, where, preflight_db=copy, allow_untested=cfg.allow_untested_kobo)
        else:
            r = collection.remove_others(db, "", where, preflight_db=copy, allow_untested=cfg.allow_untested_kobo)
    except collection.CollectionError as ex:
        log.warning("collection not updated: %s", ex)
        said.append(f"Collection not updated: {str(ex).split('. ')[0].rstrip('.')}.")
        return False
    if r.names:
        log.info("collections removed: %s", ", ".join(r.names))
        said += [f"Collection '{n}' removed." for n in r.names]
    if name:
        log.info(r.line(name))
        if r.action in ("created", "updated"):
            said.append(f"Collection {r.line(name).removeprefix('collection ')}.")
    return r.wrote


def _with_folder_books(ids: list[str], copy: str, cfg: config.Config) -> list[str]:
    """The synced books' collection: the books of the Kobo's Lastread folder only
    when the reader asked for them there (rule P8). A book of that folder that
    syncs is not in it otherwise, as no sideloaded book is (K10)."""
    kept = [i for i in ids if not collection.FOLDER_ID_OK.match(i or "")]
    if cfg.to_kobo_collection != "synced":
        return kept
    return kept + [i for i in collection.folder_ids(copy) if i not in kept]


def _keep_folder_collection(db: str, copy: str, state_dir: str, cfg: config.Config, said: list[str], step) -> bool:
    """The books of the Kobo's Lastread folder in a collection of their own
    (rule P8), or that collection taken off the Kobo once it is not wanted.
    True when it wrote."""
    own = cfg.to_kobo_collection == "own"
    if not own and not os.path.isdir(os.path.join(state_dir, FOLDER_COLLECTION_DIR)):
        return False  # none was ever made here: nothing to keep, nothing to take off
    name = cfg.to_kobo_collection_name if own else ""
    ids = collection.folder_ids(copy) if own else []
    before = len(said)
    wrote = _keep_collection(db, copy, name, ids, state_dir, cfg, said, where=FOLDER_COLLECTION_DIR)
    if own or said[before:]:
        _collection_step(step, name, said[before:], "Folder collection")
    return wrote


class Unreadable(Exception):
    """The Kobo's database could not be copied; `why` is the OSError. Nothing was written to the Kobo."""

    def __init__(self, why: OSError):
        super().__init__(str(why))
        self.why = why


@dataclass
class Kobo:
    """The Kobo of one sync, the same in both modes: its database copied to a
    folder of this sync, and whether it is as the last sync left it."""

    mount: str
    copy: str  # the private copy everything reads from
    seen: str  # its fingerprint, and `to`
    to: str  # server mode: which server and token it was sent with, as another one has not had it
    hash_file: str  # where the last sync kept `seen`
    unchanged: bool

    @property
    def db(self) -> str:
        return os.path.join(self.mount, KOBO_DB)

    @classmethod
    def read(cls, mount: str, tmp: str, state_dir: str, hash_file: str, to: str = "") -> Kobo:
        """The copy in tmp, and the covers of the reader's own books kept. Unreadable when it cannot be."""
        db = os.path.join(mount, KOBO_DB)
        try:
            seen = _seen(db, to)
            copy = copy_database(db, tmp)
        except OSError as ex:
            log.error("cannot read the Kobo's database: %s", ex)
            raise Unreadable(ex) from ex
        hash_file = os.path.join(state_dir, hash_file)
        try:
            with open(hash_file) as fh:
                unchanged = fh.read().strip() == seen
        except FileNotFoundError:
            unchanged = False
        _keep_covers(copy, mount, state_dir)
        return cls(mount, copy, seen, to, hash_file, unchanged)

    def fill_isbns(self) -> None:
        if filled := kobo_db.fill_isbns(self.copy, self.mount):
            log.info("ISBN read from the book's own file: %d", filled)

    def done(self) -> None:
        """It was imported or uploaded as it is: not again until it changes."""
        with open(self.hash_file, "w") as fh:
            fh.write(self.seen + "\n")

    def write(self, cfg: config.Config, state_dir: str, wanted, said: list[str], step) -> bool:
        """What goes to the Kobo, after the rest of the sync: the books of the
        EPUB folder, and the collections, checked on every plug-in. wanted():
        the name of the synced books' collection and the ids in it, asked
        once the books are there; None = not known, it stays as it is. True
        when something was written."""
        wrote = _put_books(cfg.to_kobo, self.mount, state_dir, said, step) if cfg.to_kobo else False
        if (found := wanted()) is not None:
            name, ids = found
            before = len(said)
            wrote = _keep_collection(self.db, self.copy, name, _with_folder_books(ids, self.copy, cfg), state_dir, cfg, said) or wrote
            _collection_step(step, name, said[before:])
        wrote = _keep_folder_collection(self.db, self.copy, state_dir, cfg, said, step) or wrote
        if wrote:
            self._as_written()
        return wrote

    def _as_written(self) -> None:
        """The Kobo as our own write left it: that write is not a reason to read
        or upload it again. Unplugged right after the write, it is left
        unsaid: the next plug-in reads it once more, and that is all."""
        try:
            seen = _seen(self.db, self.to)
            with open(self.hash_file, "w") as fh:
                fh.write(seen + "\n")
        except OSError as ex:
            log.info("the Kobo as written is not remembered: %s", ex)


def _seen(db: str, to: str) -> str:
    return fingerprint(db) + (f" {to}" if to else "")


def _sync_here(computer: Computer, cfg: config.Config, mount: str | None, state_dir: str, client=None, step=lambda row: None) -> Outcome:
    """Local mode: the books are imported here and the engine runs here."""
    where = "in the app" if computer.in_app else "on the page"  # where a match is chosen and Hardcover connected
    db_path = os.path.join(state_dir, "state.db")
    con = state.connect(db_path)
    reader = accounts.local_reader(con, getpass.getuser())
    said, wrote, imported = [], False, False
    device, earlier = "", None  # for the webhook: which Kobo was read, and its books just before
    books, live = [], False
    with tempfile.TemporaryDirectory(prefix="khs-") as tmp:
        kobo = None
        if not mount:
            step(Row(NOTE, "Kobo", "Not plugged in: only Hardcover is brought up to date"))
        else:
            kobo = Kobo.read(mount, tmp, state_dir, IMPORTED)
            # Unchanged since the last import, and the state still has that import: a state.db that
            # was deleted, or made anew by the page or `token` since, has the Kobo read again whatever
            # it was last time. Skipped on an empty state, the collection would come off the Kobo.
            known = con.execute("select 1 from device where reader=? and device=?", (reader["name"], kobo_db.device(mount).name)).fetchone()
            if kobo.unchanged and known is not None:
                log.info("unchanged since last import, import skipped")
                step(Row(OK, "Kobo", f"{_model(mount)}: nothing new since the last sync"))
            else:
                kobo.fill_isbns()
                books_db = kobo_db.open_db(kobo.copy, allow_user_table=True)  # the copy never leaves this folder
                try:
                    on_kobo = kobo_db.read_books(books_db)
                finally:
                    books_db.close()
                device = kobo_db.device(mount).name
                earlier = export.before(con, reader["name"], device)
                result = state.import_books(con, reader["name"], device, on_kobo, source="usb")
                kobo.done()
                log.info("imported: %s", result)
                imported = True
                n = int(result.get("changed", 0)) + int(result.get("tracked_added", 0))
                if n:
                    said.append(f"{plural(n, 'book')} updated.")
                step(Row(OK, "Kobo", f"{_model(mount)}: {plural(n, 'book')} updated" if n else f"{_model(mount)}: read, nothing changed"))

        # Hardcover: the same run as on the server. Dry run until the reader goes live.
        ended = failed = False
        try:
            token = page.KeptToken(computer).usable()  # an OAuth connection is renewed here when it is about to run out
        except hardcover.HardcoverError as ex:
            token, ended, failed = "", True, True
            job.could_not_start(db_path, reader["name"], bool(reader["hardcover_live"]), str(ex))
            said.append(f"{ex}.")
            step(Row(FAIL, "Hardcover", said[-1]))
        if ended:
            pass  # said above: the connection to Hardcover cannot be used
        elif token or client:
            live = bool(reader["hardcover_live"])
            r = job.run(db_path, reader["name"], live, client=client, token=token)
            books = r.get("books", [])
            if r.get("status") == "failed":
                failed = True
                said.append(f"{r.get('fatal', 'The sync to Hardcover failed')}.")
                step(Row(FAIL, "Hardcover", said[-1]))
            elif live:
                said += [
                    f"{r[k]} {text}"
                    for k, text in (("sent", "sent to Hardcover."), ("adopted", "taken over from Hardcover."), ("errors", "failed."))
                    if r.get(k)
                ]
                did = [f"{r[k]} {text}" for k, text in (("sent", "sent"), ("adopted", "taken over"), ("errors", "failed")) if r.get(k)]
                step(Row(WARN if r.get("errors") else OK, "Hardcover", ", ".join(did) if did else "Up to date: nothing to send"))
            elif r.get("planned"):
                said.append(f"{r['planned']} would be sent to Hardcover (dry run).")
                step(Row(NOTE, "Hardcover", f"Dry run: {r['planned']} would be sent"))
            else:
                step(Row(NOTE, "Hardcover", "Dry run: nothing to send"))
            if r.get("uncertain"):
                said.append(f"{r['uncertain']} need a match {where}.")
                step(
                    Row(
                        WARN,
                        "Matches",
                        f"{plural(r['uncertain'], 'book')} {'needs' if r['uncertain'] == 1 else 'need'} a match {where}",
                    )
                )
        else:
            if imported:
                said.append(f"Not connected to Hardcover yet: connect {where}.")
            step(Row(NOTE, "Hardcover", f"Not connected yet: connect {where}"))

        def wanted() -> tuple[str, list[str]]:
            rows = con.execute("select * from reader_book where reader=? order by last_read desc", (reader["name"],))
            return (reader["kobo_collection"] or "").strip(), [b["content_id"] for b in rows if state.syncs(b)]

        if kobo:
            wrote = kobo.write(cfg, state_dir, wanted, said, step)
    if cfg.export_to:
        _keep_export(con, reader["name"], cfg.export_to, said, step)
    if cfg.webhook_url and imported:  # only a sync that read something new from the Kobo
        _post_webhook(computer, con, reader["name"], device, earlier, cfg.webhook_url, said, step)
    con.close()
    out = _finish(computer, cfg, mount, said, wrote, hardcover_failed=failed)
    out.books, out.live = books, live
    out.finished = finished_books(books, state_dir)
    return out


def _keep_covers(copy: str, mount: str, state_dir: str) -> None:
    """The cover of each book put on the Kobo by hand, from its own EPUB, kept
    here: also at a sync with nothing new, as a book may only have come before
    this version. It is a picture for the list: trouble here never stops a sync."""
    from ..web import covers

    kept = 0
    try:
        for cid, path in kobo_db.own_files(copy, mount):
            if not covers.own_path(state_dir, cid) and (data := epub.cover(path)):
                covers.keep_own(state_dir, cid, data)
                kept += 1
    except OSError as ex:
        log.warning("covers from the books' own files: %s", ex)
    if kept:
        log.info("cover read from the book's own file: %d", kept)


def keep_folder_covers(folder: str, state_dir: str, books: list[dict] | None = None) -> int:
    """The cover of each book of the EPUB folder that is on a Kobo, from its
    file in the folder, kept here under the id the Kobo knows it by: the list
    shows it without the Kobo being plugged in again. books: tokobo.books of
    the folder, when the caller has it. A picture for the list: trouble here
    never stops what asked for it. Returns how many were kept."""
    from ..web import covers

    kept = 0
    try:
        for b in tokobo.books(folder, state_dir) if books is None else books:
            without = [i for i in b["ids"] if not covers.own_path(state_dir, i)]
            if without and (data := epub.cover(os.path.join(folder, b["name"]))):
                for i in without:
                    covers.keep_own(state_dir, i, data)
                kept += len(without)
    except OSError as ex:
        log.warning("covers from the folder's own files: %s", ex)
    if kept:
        log.info("cover read from the folder's own file: %d", kept)
    return kept


def finished_books(books: list[dict], state_dir: str) -> list[dict]:
    """The books a sync marked Read on Hardcover, each with its cover's file ("" without one):
    a notification each, with the picture. Only what was sent: a dry run marks nothing."""
    from ..web import covers

    return [
        {"title": b["title"], "cover": covers.own_path(state_dir, b["id"]) or covers.cover_path(state_dir, b["image_id"]) or ""}
        for b in books
        if b["went"] == "sent" and b["kind"] == "read"
    ]


def _put_books(folder: str, mount: str, state_dir: str, said: list[str], step) -> bool:
    """`to-kobo FOLDER`: the books of that folder this Kobo does not have
    from here yet, put on it (tokobo, P1-P6). True when a file was written."""
    if not os.path.isdir(folder):
        said.append(f"No books put on the Kobo: {folder} is not there.")
        step(Row(WARN, "To Kobo", f"{folder} is not there", "Plug in the disk it is on, or choose another with `lastread to-kobo`."))
        return False
    try:
        r = tokobo.put(folder, mount, kobo_db.device(mount).name, state_dir)
    except OSError as ex:
        log.warning("books not put on the Kobo: %s", ex)
        said.append(f"No books put on the Kobo ({ex.strerror or ex}).")
        step(Row(WARN, "To Kobo", f"Not done: {ex.strerror or ex}"))
        return False
    log.info(
        "to the Kobo: %d put, %d refused, %d unread, %d left (%s)", len(r.put), len(r.refused), len(r.unread), r.left, r.why_left or "-"
    )
    keep_folder_covers(folder, state_dir)  # of what just went, and of what went before this was done
    told = []
    if r.put:
        told.append(f"{plural(len(r.put), 'book')} put on the Kobo.")
    for name, why in r.refused:
        told.append(f"{name} not put on the Kobo: {why}.")
    for name, why in r.unread:  # the file here, not the book: said, and tried again at the next plug-in
        told.append(f"{name} not put on the Kobo yet: this computer could not read it ({why}).")
    if r.left:
        told.append(
            f"{plural(r.left, 'book')} not put on the Kobo: "
            + {"full": "it is full.", "unplugged": "it was unplugged; the rest go next time."}.get(
                r.why_left, f"it refused to be written to ({r.why_left}); the rest go next time."
            )
        )
    said += told
    if not told:
        step(Row(OK, "To Kobo", f"Nothing new in {folder}"))
    else:
        text = " ".join(told).rstrip(".")
        if r.put:  # how they went, for whoever watches; the notification does not say it (P7)
            text = text.replace(" put on the Kobo", " put on the Kobo" + _how(r), 1)
        step(Row(WARN if r.refused or r.unread or r.left or r.unconverted else OK, "To Kobo", text))
    return bool(r.put)


def _how(r: tokobo.Result) -> str:
    if r.unconverted:
        return f" ({', '.join(r.unconverted)} as EPUB: kepubify could not convert {'it' if len(r.unconverted) == 1 else 'them'})"
    if r.as_epub:
        return " as EPUB (kepubify is not installed)"
    return " as kepub"


def _keep_export(con, reader: str, path: str, said: list[str], step) -> None:
    """`export --every-sync`: the file a dashboard reads, after every sync.
    Quiet when it works, as the sync's own notification is; a file that
    cannot be written is said, and the sync still counts as done."""
    try:
        export.write(path, export.document(con, reader, f"lastread {__version__}", stats.stats(con, reader)))
    except OSError as ex:
        log.warning("export not written to %s: %s", path, ex)
        said.append(f"Export not written ({ex.strerror or ex}).")
        step(Row(WARN, "Export", f"Not written to {path}: {ex.strerror or ex}"))
        return
    step(Row(OK, "Export", f"Written to {path}"))


def _post_webhook(computer: Computer, con, reader: str, device: str, earlier, url: str, said: list[str], step) -> None:
    """`webhook URL`: this sync, POSTed to the reader's own address. Quiet
    when it works; a failure is said, and the sync still counts as done."""
    body = export.sync_event(con, reader, device, earlier, f"lastread {__version__}", stats.stats(con, reader))
    try:
        webhook.post(url, computer.secret(WEBHOOK), body)
    except webhook.WebhookError as ex:
        log.warning("webhook not sent: %s", ex)
        said.append(f"Webhook not sent: {ex}.")
        step(Row(WARN, "Webhook", f"Not sent: {ex}"))
        return
    log.info("webhook sent: %d changed", len(body["changed"]))
    step(Row(OK, "Webhook", f"Sent to {webhook.host(url)}"))


def _sync_to_server(computer: Computer, cfg: config.Config, mount: str, state_dir: str, opener, step=lambda row: None) -> Outcome:
    token = computer.secret(UPLOAD)
    if not token:
        log.error("no upload token in the secret store")
        how = "open Lastread and choose Set up" if computer.in_app else "run `lastread setup` again"
        return Outcome(False, message=f"No upload token on this computer; {how}.", about="Setup")
    server = remote.Server(cfg.server, token, opener)
    to = hashlib.sha256(f"{server.url}\n{token}".encode()).hexdigest()

    def wanted() -> tuple[str, list[str]] | None:
        try:
            name, ids = server.collection() or ("", [])  # no name set on the server: no collection wanted
            return name, list(ids)
        except remote.ServerError as ex:
            log.warning("collection request failed: %s", ex)
            step(Row(WARN, "Collection", f"Left as it is: {server.host} could not be asked which books belong in it"))
            return None

    said = []
    with tempfile.TemporaryDirectory(prefix="khs-") as tmp:
        kobo = Kobo.read(mount, tmp, state_dir, UPLOADED, to)
        step(Row(OK, "Kobo", _model(mount)))
        if kobo.unchanged:
            log.info("unchanged since last upload, upload skipped")
            step(Row(OK, "Upload", f"Nothing new for {server.host} since the last upload"))
        else:
            kobo.fill_isbns()
            small = os.path.join(tmp, "upload.sqlite")
            kobo_db.export_for_upload(kobo.copy, small)
            with open(small, "rb") as fi, gzip.open(small + ".gz", "wb", compresslevel=9) as fo:
                shutil.copyfileobj(fi, fo)
            try:
                result = server.upload(small + ".gz", kobo_db.device(mount).name)
            except remote.ServerError as ex:
                log.error("upload failed: %s", ex)
                return Outcome(False, FAILED, str(ex), about="Upload")
            kobo.done()
            log.info("uploaded: %s", result)
            n = int(result.get("changed", 0)) + int(result.get("tracked_added", 0))
            said.append(f"{plural(n, 'book')} updated.")
            step(Row(OK, "Upload", f"Sent to {server.host}: {plural(n, 'book')} updated"))

        wrote = kobo.write(cfg, state_dir, wanted, said, step)

    return _finish(computer, cfg, mount, said, wrote)
