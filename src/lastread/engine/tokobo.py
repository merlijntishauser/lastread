"""Books from a folder of the reader's, put on the Kobo when it is plugged
in (docs/plans/2026-11-01-to-kobo-folder-design.md; rules P1-P6).

Only files are written, into one folder on the Kobo (FOLDER). The Kobo's
database is never opened for this: the Kobo finds the new files itself
after the eject. What was put on which Kobo is remembered in the state
folder (REMEMBERED), by each file's SHA-256, so a book is put on each Kobo
once, and one deleted on the Kobo stays deleted. The hashes of the
folder's files are kept there too, by path, size and time, so a folder of
hundreds of books is not read whole at every plug-in.

A book with DRM is not copied: it would not open on the Kobo. Nothing is
ever decrypted; the file is only looked at for the marks DRM leaves.

A plain EPUB goes on the Kobo as kepub when kepubify is there (P7): the
Kobo's own renderer, with its reading statistics. kepubify (MIT, by
Patrick Gaskin) comes with the Mac app, and elsewhere is the reader's own
install; it is run on a copy in a
temporary folder of this computer, never on the Kobo and never on the
reader's file. Seen with kepubify 4.0.4: `kepubify -o OUT IN` with one
input and an OUT that does not exist writes OUT, keeps the OPF (and so
the ISBN, M10), and exits non-zero on a book it cannot read.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime

from . import epub
from .kobo_db import GONE, ONBOARD

log = logging.getLogger(__name__)

FOLDER = "Lastread"  # on the Kobo's own storage
PARTIAL = ".lastread-"  # a copy on its way: hidden, so the Kobo does not list it
REMEMBERED = "to-kobo.json"
SPARE = 50 << 20  # room left on the Kobo after a copy
MANY = 20  # more than this at once is asked about first (`to-kobo --yes`)
KEPUB = ".kepub.epub"
CONVERT_SECONDS = 300  # one book; kepubify takes a second or two
# Where kepubify is when the plug-in trigger's PATH does not have it: Homebrew's, and `go install`'s.
KEPUBIFY_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "~/go/bin")
# The Mac app's own, next to the Python it runs on (Contents/Resources/bin, build.sh): looked at first.
BUNDLED = os.path.join(os.path.dirname(sys.prefix), "bin", "kepubify")
# Font obfuscation is not DRM: the book opens anywhere (EPUB 3, 4.2; Adobe's older one).
FONTS = {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}
# A copy refused for the whole Kobo, not for one book: the rest would hear the same.
WHOLE_KOBO = (errno.EROFS, errno.EACCES, errno.EPERM, errno.ENOSPC, errno.EDQUOT)
# Not allowed in a name on the Kobo's FAT storage; put as "_" instead.
NOT_ON_FAT = str.maketrans({c: "_" for c in '<>:"/\\|?*'} | {chr(c): "_" for c in range(32)})


@dataclass
class Result:
    put: list[str] = field(default_factory=list)  # file names, as they are on the Kobo now
    refused: list[tuple[str, str]] = field(default_factory=list)  # (file name, why), said once per file
    left: int = 0  # not put this time: the Kobo is full, or went away
    kepubify: str = ""  # the kepubify that converted, "" when there is none
    as_epub: list[str] = field(default_factory=list)  # plain EPUBs put on the Kobo as they are
    unconverted: list[str] = field(default_factory=list)  # of those, the ones kepubify could not convert
    why_left: str = ""  # "full", "unplugged", or what the Kobo said when it refused every copy
    unread: list[tuple[str, str]] = field(default_factory=list)  # (file name, why) this computer could not read it: tried again


def books_in(folder: str) -> list[str]:
    """The EPUBs in the folder and the folders in it, sorted; hidden ones
    left out (P1, P2)."""
    found = []
    for here, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        found += [os.path.join(here, f) for f in sorted(names) if f.lower().endswith(".epub") and not f.startswith(".")]
    return found


def drm(path: str) -> str:
    """Why this EPUB would not open on the Kobo, "" when it would (P2).
    Unread when it is this computer that cannot read the file: that says
    nothing about the book. A file macOS keeps in iCloud is not opened at
    all: a sync the Kobo started can read something that is not the book
    there, without an error (P9)."""
    if _away(path):
        raise Unread(IN_ICLOUD)
    try:
        why = _drm(path)
    except OSError as ex:
        raise Unread(_why_unread(path, ex)) from ex
    if why == NOT_AN_EPUB and _away(path):  # taken off the disk while it was read
        raise Unread(IN_ICLOUD)
    return why


SF_DATALESS = 0x40000000  # macOS: the file's contents are in iCloud, not on this disk
IN_ICLOUD = "macOS keeps it in iCloud, not on this computer; open its folder in the Finder to download it"
# Of the refusals, the one a read that went wrong here can give: looked at again at every plug-in (P9).
NOT_AN_EPUB = "it is not an EPUB that can be read"


def _away(path: str) -> bool:
    """Whether macOS keeps the file in iCloud and not on this disk."""
    try:
        return bool(getattr(os.stat(path), "st_flags", 0) & SF_DATALESS)
    except OSError:
        return False


def _why_unread(path: str, ex: OSError) -> str:
    """Why a file here could not be read, in words that say what to do when
    macOS keeps it in iCloud: a sync the Kobo started is not let in there."""
    return IN_ICLOUD if _away(path) else ex.strerror or str(ex)


def _drm(path: str) -> str:
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "META-INF/rights.xml" in names:
                return "it has Adobe DRM; open it with Adobe Digital Editions"
            if "META-INF/license.lcpl" in names:
                return "it has Readium LCP DRM; open it with the app of the shop or library"
            if "META-INF/encryption.xml" in names:
                root = ET.fromstring(epub.read(z, "META-INF/encryption.xml"))
                methods = {el.get("Algorithm", "") for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "EncryptionMethod"}
                if methods - FONTS:
                    return "it is encrypted (DRM)"
    except OSError:
        raise  # the file here, not the book: drm() says so
    except epub.UNREADABLE as ex:
        log.warning("an EPUB could not be read as one: %s: %s", type(ex).__name__, ex)
        return NOT_AN_EPUB
    return ""


def waiting(folder: str, device: str, state_dir: str) -> list[str]:
    """The books in the folder this Kobo has not been given yet; with
    device "", the ones no Kobo has been given yet."""
    remembered = _remembered(state_dir)
    kobos = remembered["kobos"]
    done = kobos.get(device, {}) if device else {sha for books in kobos.values() for sha in books}
    out = [p for p in books_in(folder) if (sha := _read(remembered, p)[0]) and sha not in done]
    _keep(state_dir, remembered)
    return out


class Refused(ValueError):
    """A folder that is not taken: key names the reason (strings for the page), n the books waiting."""

    def __init__(self, key: str, text: str, n: int = 0):
        super().__init__(text)
        self.key, self.n = key, n


def choose(folder: str, mount: str | None, state_dir: str, yes: bool = False) -> tuple[str, int]:
    """The folder as it is kept (absolute), and how many of its books no
    Kobo has yet; Refused when it cannot be taken: not a folder, on the
    Kobo itself, or more than MANY books at once without yes (P1). The
    command, the page and the Mac app all choose through this."""
    folder = os.path.abspath(os.path.expanduser(folder.strip()))
    if not os.path.isdir(folder):
        raise Refused("not_a_folder", f"{folder} is not a folder.")
    if mount and inside(folder, mount):
        raise Refused("on_the_kobo", f"{folder} is on the Kobo itself; choose a folder on this computer.")
    n = len(waiting(folder, "", state_dir))
    if n > MANY and not yes:
        raise Refused("too_many", f"{n} books in {folder} would go on the Kobo at the next plug-in.", n)
    return folder, n


def summary(folder: str, state_dir: str) -> dict:
    """What the page and the app show about the folder: whether it is
    there, how many books it holds and how many wait for a Kobo, the ones
    that were refused (still in the folder) and why, the kepubify that
    converts them ("" for none), and each book (books())."""
    out = {"folder": folder, "there": bool(folder) and os.path.isdir(folder), "books": 0, "waiting": 0, "refused": [], "list": []}
    out["kepubify"] = find_kepubify()
    if not out["there"]:
        return out
    out["list"] = books(folder, state_dir)
    out["books"] = len(out["list"])
    out["waiting"] = sum(1 for b in out["list"] if b["kobo"] == "waiting")
    out["refused"] = [{"name": os.path.basename(b["name"]), "why": b["why"]} for b in out["list"] if b["kobo"] == "refused"]
    return out


def books(folder: str, state_dir: str) -> list[dict]:
    """Each book of the folder: its name there (with the folder it is in),
    what it says of itself (epub.about), and where it is with the Kobos:
    "on" one, "refused" (why says why), or "waiting" for the next plug-in.
    For one on a Kobo, when it went (at), its format (kepub or EPUB), and the
    ids the Kobo knows it by (its ContentID: the id of `books --json`)."""
    remembered = _remembered(state_dir)
    out = []
    for path in books_in(folder):
        sha, unread = _read(remembered, path)
        if unread:  # listed with why; the other books are not held up by it
            about = {"title": "", "author": "", "isbn": epub.in_name(path)}
            out.append(
                {"name": os.path.relpath(path, folder), **about, "kobo": "refused", "why": unread, "at": "", "format": "", "ids": []}
            )
            continue
        on = [kobo[sha] for kobo in remembered["kobos"].values() if sha in kobo]
        put = sorted((v for v in on if not v.get("refused")), key=lambda v: v.get("at", ""))
        refused = next((v["refused"] for v in on if v.get("refused")), "")
        name = put[0]["name"] if put else os.path.basename(path)
        out.append(
            {
                "name": os.path.relpath(path, folder),
                **_about(remembered, path),
                "kobo": "on" if put else "refused" if refused else "waiting",
                "why": "" if put else refused,
                "at": put[0].get("at", "") if put else "",
                "format": ("kepub" if name.lower().endswith(KEPUB) else "epub") if put else "",
                "ids": sorted({ONBOARD + _where(v) for v in put if _where(v)}),
            }
        )
    _keep(state_dir, remembered)
    return out


def inside(folder: str, mount: str) -> bool:
    """Whether the folder is on the Kobo itself: then there is nothing to put there."""
    folder, mount = os.path.realpath(folder), os.path.realpath(mount)
    return folder == mount or folder.startswith(mount + os.sep)


def find_kepubify() -> str:
    """kepubify: the Mac app's own, else one installed on the PATH, or
    where Homebrew and Go put it; "" when there is none."""
    if os.path.isfile(BUNDLED) and os.access(BUNDLED, os.X_OK):
        return BUNDLED
    for d in ("", *KEPUBIFY_DIRS):
        found = shutil.which("kepubify", path=os.path.expanduser(d) if d else None)
        if found:
            return found
    return ""


def put(folder: str, mount: str, device: str, state_dir: str, kepubify: str | None = None) -> Result:
    """Put each book of the folder on the Kobo at mount that this Kobo has
    not had from here yet. device names the Kobo (kobo_db.Device.name).
    kepubify: the program to convert with; None looks for it, "" is none."""
    r = Result()
    if inside(folder, mount):
        return r
    remembered = _remembered(state_dir)
    done = remembered["kobos"].setdefault(device, {})
    target = os.path.join(mount, FOLDER)
    todo = [(p, sha) for p in books_in(folder) if (sha := _read(remembered, p)[0]) and (sha not in done or _again(done[sha]))]
    _keep(state_dir, remembered)
    if not todo:
        return r
    os.makedirs(target, exist_ok=True)
    for stale in os.listdir(target):  # left by a copy the Kobo was pulled out of (P5)
        if stale.startswith(PARTIAL):
            os.unlink(os.path.join(target, stale))
    there = _on_the_kobo(mount)
    r.kepubify = find_kepubify() if kepubify is None else kepubify
    with tempfile.TemporaryDirectory(prefix="khs-kepub-") as tmp:
        _put_each(r, todo, there, mount, target, tmp, done, remembered, state_dir)
    return r


def _put_each(r: Result, todo, there, mount: str, target: str, tmp: str, done: dict, remembered: dict, state_dir: str) -> None:
    for n, (path, sha) in enumerate(todo):
        name = os.path.basename(path)
        try:
            size = os.path.getsize(path)
        except OSError as ex:  # gone from the folder since it was listed
            log.warning("a book could not be read, left for the next sync: %s", ex.strerror or ex)
            continue
        if (name.lower(), size) in there and (same := _same(path, sha, there[name.lower(), size])):
            # Already on the Kobo: by hand, or a copy not remembered.
            done[sha] = {"name": name, "at": _now(), "found": True, "path": os.path.relpath(same, mount).replace(os.sep, "/")}
            _keep(state_dir, remembered)
            continue
        try:
            why = drm(path)
        except Unread as ex:  # the file here, not the book: it is not refused, and is tried again (P5)
            log.warning("a book could not be read, left for the next sync: %s", ex)
            r.unread.append((name, str(ex)))
            continue
        if why:
            if sha not in done:  # one looked at again (_again) was said already
                r.refused.append((name, why))
                done[sha] = {"name": name, "at": _now(), "refused": why}
                _keep(state_dir, remembered)
            continue
        if _full(mount, size):
            r.left, r.why_left = len(todo) - n, "full"
            break
        if _changed(remembered, path):  # still being written: it waits for a plug-in when it has settled
            log.info("a book changed since it was read, left for the next sync")
            continue
        try:
            landed = _send(r, path, sha, mount, target, tmp)
        except Unread as ex:
            # The file on this computer, not the Kobo: it waits until it can be read, and the rest still go.
            log.warning("a book could not be read, left for the next sync: %s", ex)
            if os.path.exists(path):  # one taken out of the folder meanwhile is nothing to tell
                r.unread.append((name, str(ex)))
            continue
        except KoboStops as ex:
            r.left, r.why_left = len(todo) - n, str(ex)
            break
        except KoboRefuses as ex:  # said once, the rest still go
            log.warning("a book was not put on the Kobo: %s", ex)
            r.refused.append((name, f"the Kobo would not take it ({ex})"))
            done[sha] = {"name": name, "at": _now(), "refused": str(ex)}
            _keep(state_dir, remembered)
            continue
        if _changed(remembered, path):  # written to during the copy: what landed may be neither version
            log.info("a book changed while it was copied, taken off and left for the next sync")
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(target, landed))
            continue
        r.put.append(landed)
        done[sha] = {"name": landed, "at": _now()}
        _keep(state_dir, remembered)


class KoboStops(Exception):
    """The Kobo takes nothing more now; str() is Result.why_left: "unplugged", or what it said."""


class KoboRefuses(Exception):
    """The Kobo would not take this one book, for a name too long or the like; str() says why."""


def _full(mount: str, size: int) -> bool:
    """Whether a book of this size would leave the Kobo without room to spare."""
    return shutil.disk_usage(mount).free < size + SPARE


def _send(r: Result, path: str, sha: str, mount: str, target: str, tmp: str) -> str:
    """One file into target, an EPUB as kepub when kepubify can (P7; tmp is
    where it converts): the name it got there. KoboStops or KoboRefuses when
    the Kobo does not take it, Unread when it is the file here that fails."""
    name = os.path.basename(path)
    source, as_name = path, fat_name(name)
    if name.lower().endswith(".epub") and not name.lower().endswith(KEPUB):
        converted = _kepub(r.kepubify, path, tmp) if r.kepubify else ""
        if converted:
            source, as_name = converted, fat_name(os.path.basename(converted))
        else:
            r.as_epub.append(name)
            if r.kepubify:
                r.unconverted.append(name)
    try:
        if not os.path.isdir(target):
            os.mkdir(target)  # not its parents: a Kobo that is gone is not made anew on this computer
        return _copy(source, target, as_name, sha)
    except OSError as ex:
        if not os.path.isdir(mount) or ex.errno in GONE:
            raise KoboStops("unplugged") from ex
        why = ex.strerror or str(ex)
        raise (KoboStops if ex.errno in WHOLE_KOBO else KoboRefuses)(why) from ex
    finally:
        if source != path:
            os.unlink(source)


BY_HAND = (".epub", ".pdf")  # what put_files takes: a PDF goes as it is, the Kobo reads it


def put_files(paths: list[str], mount: str, kepubify: str | None = None) -> Result:
    """These files, put on the Kobo at mount now (G1): a book handed over
    by hand, also to a Kobo that is not the reader's. Into the same one
    folder (P1), never over another file (P4), whole or not at all (P5),
    an EPUB as kepub when kepubify is there (P7) and not one with DRM (P2);
    a PDF as it is. Nothing is remembered: this is not the folder that is
    kept in step, and a book given twice is on the Kobo twice."""
    r = Result()
    target = os.path.join(mount, FOLDER)
    r.kepubify = find_kepubify() if kepubify is None else kepubify
    with tempfile.TemporaryDirectory(prefix="khs-kepub-") as tmp:
        for n, path in enumerate(paths):
            path = os.path.abspath(os.path.expanduser(path))
            name = os.path.basename(path)
            kind = next((k for k in BY_HAND if name.lower().endswith(k)), "")
            try:
                if not os.path.isfile(path):
                    raise Refused("not_a_file", "it is not a file" if os.path.exists(path) else "it is not there")
                if not kind or name.startswith("."):
                    raise Refused("not_a_book", "it is not an EPUB or a PDF")
                if inside(path, mount):
                    raise Refused("on_the_kobo", "it is on the Kobo already")
                try:
                    size, sha = os.path.getsize(path), _sha256(path)
                    with open(path, "rb") as fh:
                        head = fh.read(1024)
                except OSError as ex:
                    raise Unread(_why_unread(path, ex)) from ex
                if kind == ".pdf" and b"%PDF-" not in head:
                    raise Refused("not_a_pdf", "it is not a PDF that can be read")
                if kind == ".epub" and (why := drm(path)):
                    raise Refused("drm", why)
            except Refused as ex:
                r.refused.append((name, str(ex)))
                continue
            except Unread as ex:
                r.unread.append((name, str(ex)))
                continue
            if _full(mount, size):
                r.left, r.why_left = len(paths) - n, "full"
                break
            try:
                r.put.append(_send(r, path, sha, mount, target, tmp))
            except Unread as ex:
                r.unread.append((name, str(ex)))
            except KoboStops as ex:
                r.left, r.why_left = len(paths) - n, str(ex)
                break
            except KoboRefuses as ex:
                r.refused.append((name, f"the Kobo would not take it ({ex})"))
    return r


def in_folder(mount: str) -> list[dict]:
    """The books in the Kobo's Lastread folder now: {"name", "size", "format"}
    each, by name. What this tool put there, by the folder or by hand, and
    nothing else on the Kobo: its other books are not this tool's to list."""
    target = os.path.join(mount, FOLDER)
    out = []
    try:
        names = sorted(os.listdir(target), key=str.lower)
    except OSError:
        return out
    for name in names:
        low, path = name.lower(), os.path.join(target, name)
        if name.startswith(".") or not low.endswith(BY_HAND) or not os.path.isfile(path):
            continue
        out.append({"name": name, "size": os.path.getsize(path), "format": "kepub" if low.endswith(KEPUB) else low.rsplit(".", 1)[-1]})
    return out


def take_off(mount: str, name: str) -> None:
    """One book out of the Kobo's Lastread folder (G2): only a book
    in_folder lists, by its name there, so nothing else on the Kobo can be
    reached. The Kobo forgets the book itself when it is unplugged."""
    if name not in {b["name"] for b in in_folder(mount)}:
        raise Refused("not_there", f"{name} is not in the Kobo's {FOLDER} folder.")
    os.unlink(os.path.join(mount, FOLDER, name))


def _kepub(kepubify: str, path: str, tmp: str) -> str:
    """The book converted to kepub in tmp, or "" when kepubify did not
    manage (P7): then it goes as it is."""
    name = os.path.basename(path)
    out = os.path.join(tmp, name[: -len(".epub")] + KEPUB)
    try:
        done = subprocess.run(
            [kepubify, "-o", out, path], stdin=subprocess.DEVNULL, capture_output=True, timeout=CONVERT_SECONDS, check=False
        )
    except (OSError, subprocess.SubprocessError) as ex:
        log.warning("kepubify did not run: %s", ex)
        done = None
    if done is not None and done.returncode == 0 and zipfile.is_zipfile(out):
        return out
    if done is not None:
        log.warning("kepubify could not convert a book (exit %s)", done.returncode)
    if os.path.exists(out):
        os.unlink(out)
    return ""


def fat_name(name: str) -> str:
    """name as the Kobo's FAT storage can hold it."""
    return name.translate(NOT_ON_FAT).rstrip(" .") or "_"


def _copy(path: str, target: str, name: str, sha: str) -> str:
    """One book into target as name, completely or not at all (P4, P5): a
    hidden partial copy, flushed, then renamed to a name nothing else has.
    The partial copy is named by the book's hash, short whatever the name.
    Unread when it is the file here that fails, OSError when it is the Kobo."""
    partial = os.path.join(target, PARTIAL + sha[:16] + ".partial")
    if _away(path):  # what a sync the Kobo started reads of it may not be the book (P9)
        raise Unread(IN_ICLOUD)
    try:
        try:
            src = open(path, "rb")  # noqa: SIM115 (closed by the with below)
        except OSError as ex:
            raise Unread(_why_unread(path, ex)) from ex
        with src, open(partial, "wb") as dst:
            shutil.copyfileobj(_Source(src), dst, 1 << 20)
            dst.flush()
            os.fsync(dst.fileno())
        landed = _free_name(target, name)
        os.rename(partial, os.path.join(target, landed))
    except Unread:
        with contextlib.suppress(OSError):
            os.unlink(partial)
        raise
    except OSError as ex:
        if ex.errno not in GONE:  # a Kobo pulled out takes it along; the next plug-in clears what is left
            with contextlib.suppress(OSError):
                os.unlink(partial)
        raise
    return landed


def _free_name(target: str, name: str) -> str:
    """name, or name with a number when the Kobo has one by that name (P4)."""
    stem, ext = (name[: -len(KEPUB)], KEPUB) if name.lower().endswith(KEPUB) else os.path.splitext(name)
    taken = {f.lower() for f in os.listdir(target)}
    candidate, n = name, 1
    while candidate.lower() in taken:
        n += 1
        candidate = f"{stem} ({n}){ext}"
    return candidate


def _on_the_kobo(mount: str) -> dict[tuple[str, int], list[str]]:
    """The books already on the Kobo, by (name, size): where to look for one
    put there by hand. Hidden folders (.kobo and the like) are not books."""
    found: dict[tuple[str, int], list[str]] = {}
    for here, dirs, names in os.walk(mount):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in names:
            if f.lower().endswith(".epub") and not f.startswith("."):
                p = os.path.join(here, f)
                try:
                    found.setdefault((f.lower(), os.path.getsize(p)), []).append(p)
                except OSError:
                    pass
    return found


def _same(path: str, sha: str, candidates: list[str]) -> str:
    """The one of candidates that is this book, "" for none. One that cannot
    be read on the Kobo is not taken for it, and does not stop the others."""
    for c in candidates:
        try:
            if _sha256(c) == sha:
                return c
        except OSError as ex:
            log.warning("a book on the Kobo could not be read: %s", ex.strerror or ex)
    return ""


class Unread(Exception):
    """A book's file on this computer could not be read: gone since it was
    listed, a link to nothing, not allowed. That is the file's trouble, not
    the Kobo's, so it is never taken for a Kobo that was unplugged or that
    refuses to be written to."""


class _Source:
    """The book's file while it is copied: what goes wrong reading it is
    Unread, so only the Kobo's side of the copy is left to be an OSError."""

    def __init__(self, fh):
        self._fh = fh

    def read(self, n: int = -1) -> bytes:
        try:
            return self._fh.read(n)
        except OSError as ex:
            raise Unread(ex.strerror or str(ex)) from ex


def _read(remembered: dict, path: str) -> tuple[str, str]:
    """(the file's hash, "") or ("", why this computer cannot read it): one
    such file is left out and does not stop the folder's other books."""
    try:
        return _hash(remembered, path), ""
    except OSError as ex:
        return "", f"this computer cannot read it ({ex.strerror or ex})"


def _hash(remembered: dict, path: str) -> str:
    """The file's SHA-256, from what is kept when the file has not changed since."""
    st = os.stat(path)
    key = [st.st_size, st.st_mtime_ns]
    kept = remembered["files"].get(path)
    if kept and kept[:2] == key:
        return kept[2]
    sha = _sha256(path)
    remembered["files"][path] = [*key, sha]
    return sha


def _changed(remembered: dict, path: str) -> bool:
    """Whether the file is no longer as it was when it was hashed (_hash)."""
    try:
        st = os.stat(path)
    except OSError:
        return True
    return remembered["files"].get(path, [])[:2] != [st.st_size, st.st_mtime_ns]


def _again(given: dict) -> bool:
    """Whether a book this Kobo did not get is looked at again: one refused
    as not an EPUB, which a read gone wrong here says too (P9). DRM is
    only found in a file that was read, and the Kobo's own refusals stay."""
    return given.get("refused") == NOT_AN_EPUB


def _word(given: dict) -> tuple[bool, str]:
    """Which of two records of one book on one Kobo stands: the one put there
    over a refusal, since a book that went is never refused afterwards; then
    the later one."""
    return not given.get("refused"), given.get("at", "")


def _where(given: dict) -> str:
    """Where on the Kobo a book went, from its root; "" for one that was
    found there before this was remembered."""
    return given.get("path") or ("" if given.get("found") else f"{FOLDER}/{given['name']}")


def _about(remembered: dict, path: str) -> dict:
    """epub.about, kept with the file's hash (after _hash) until it changes.
    The ISBN in the name is looked at anew: one kept before that was read has none."""
    kept = remembered["files"][path]
    if len(kept) < 4:
        kept[3:] = [epub.about(path)]
    return {**kept[3], "isbn": kept[3].get("isbn") or epub.in_name(path)}


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _remembered(state_dir: str) -> dict:
    try:
        with open(os.path.join(state_dir, REMEMBERED)) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    return {"kobos": data.get("kobos") or {}, "files": data.get("files") or {}}


def _keep(state_dir: str, remembered: dict) -> None:
    """After every book, so a sync that dies keeps what it did. Files gone
    from the folder are forgotten from the hashes; the Kobos keep theirs.
    Written only when it changed: the Mac app refreshes when the state
    folder is written to, and asks for the list on every refresh.

    Readers (the list, the app) keep the hashes too, so a sync and a
    reader can write at the same time. Under a lock, the file is read
    again and merged: what was put on a Kobo is only ever added, and of two
    records of a book the later word stands (_word), so a reader that loaded
    before a sync's write cannot take it away or put its older one over it.
    `remembered` is brought up to the merge in place."""
    os.makedirs(state_dir, exist_ok=True)
    path = os.path.join(state_dir, REMEMBERED)
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        there = _remembered(state_dir)
        for device, theirs in there["kobos"].items():
            mine = remembered["kobos"].setdefault(device, {})
            for sha, given in theirs.items():
                if sha not in mine or _word(given) > _word(mine[sha]):
                    mine[sha] = given
        for p, kept in there["files"].items():
            remembered["files"].setdefault(p, kept)
        remembered["files"] = {p: v for p, v in remembered["files"].items() if os.path.exists(p)}
        text = json.dumps(remembered, indent=1, sort_keys=True)
        try:
            with open(path) as fh:
                if fh.read() == text:
                    return
        except OSError:
            pass
        with open(path + ".tmp", "w") as fh:
            fh.write(text)
        os.replace(path + ".tmp", path)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
