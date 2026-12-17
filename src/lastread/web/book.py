"""A book as the page draws it: its row in the list, with the two switches
and the Hardcover column, and its details with what can be done there. Drawn
from a row of reader_book alone: nothing here asks the database or looks at
the request (that is app.py). What is said of a book comes in words from
booklist.py, for the Mac app too."""

from __future__ import annotations

import json
from urllib.parse import quote

from .. import booklist
from ..engine import state
from . import marks
from .fmt import e, fmt_date, fmt_dt, fmt_dur, shorten
from .strings import T

STATE_LABEL = booklist.STATE_LABEL


# A row's switches save by themselves when kobo.js runs. Without it they
# need a button, and only then is there one.
NOSCRIPT_SET = f"<noscript><button>{T['apply_bulk']}</button></noscript>"


def book_cell(r) -> str:
    pct, done, meta = booklist.progress(r)
    tag = "" if r["history"] else f'<span class="tag" title="{e(T["new_tip"])}">{T["new_tag"]}</span>'
    if r["audio"]:
        tag += f'<span class="tag" title="{e(T["audio_tip"])}">{T["audio_tag"]}</span>'
    spans = [f"<span>{e(m)}</span>" for m in meta]
    if r["seconds_read"]:  # the time read comes last, with what it counts
        spans[-1] = f'<span title="{T["account_time_help"]}">{e(meta[-1])}</span>'
    if meta and meta[0] == f"{pct}%":  # how far is set large beside the cover instead
        spans = spans[1:]
    # How far, set large: for the eye; the line gauge says it to a screen reader.
    big = f'<span class="pct{" zero" if not pct else ""}" aria-hidden="true">{pct}<small>%</small></span>'
    label = T["finished_pin"] if done else f"{pct}%"
    # Decorative: the title is right next to it. The browser asks for covers
    # as rows scroll into view; a book without one keeps the plain tile.
    # The cover opens larger in the lightbox (kobo.js); without JS the link
    # simply opens the large image.
    src = f"/cover/{quote(r['content_id'], safe='')}"
    cover = (
        f'<a class="coverlink" href="{src}?size=large" data-title="{e(r["title"])}" data-author="{e(r["author"])}"'
        f' aria-label="{e(T["show_cover"].format(title=r["title"]))}">'
        f'<img class="cover" src="{src}" alt="" width="48" height="72" loading="lazy"></a>'
        if r["image_id"]
        else '<span class="cover"></span>'
    )
    return (
        f'<div class="bk">{big}{cover}<div class="info"><div class="title">{e(r["title"])}{tag}</div><div class="author">{e(r["author"])}</div>'
        f'<div class="bar{" done" if done else ""}" role="img" aria-label="{label}"><span style="width:{pct}%"></span></div>'
        f'<div class="meta">{"".join(spans)}</div></div></div>'
    )


def status_html(status: tuple[str, str]) -> str:
    return marks.line(*status)


def state_cell(r, back: str) -> str:
    cur = r["state"] or "kobo"
    sel = "".join(f'<option value="{s}"{" selected" if s == cur else ""}>{T[STATE_LABEL[s]]}</option>' for s in state.STATES)
    return (
        f'<form method="post" action="/state" class="stateform"><input type="hidden" name="id" value="{e(r["content_id"])}">'
        f'<input type="hidden" name="back" value="{e(back)}">'
        f'<select name="state" class="rowstate" aria-label="{e(T["col_state"])}: {e(r["title"])}">{sel}</select>'
        f'<input type="date" name="date" class="rowdate" aria-label="{e(T["state_date"])}: {e(r["title"])}" value="{e(r["state_date"] or "")}"'
        f"{'' if cur in ('finished', 'rereading') else ' hidden'}>{NOSCRIPT_SET}</form>"
    )


def edition_line(r) -> str:
    """'Blindness, Ebook' style line: the match and its edition. An edition
    chosen on Hardcover carries a stet: it is kept as it is."""
    words, kept = booklist.edition(r)
    if not words:
        return ""
    stet = f'{marks.mark("stet")}<span class="sr">{e(T["how_hardcover"])}: </span>' if kept else ""
    return f'<div class="sub">{stet}{e(words)}</div>'


def mark_html(r, status: tuple[str, str], labelled: bool = True) -> str:
    """The status line, and for a change the correction itself: the old value
    struck through, the new one after a caret, kept together on one line. The
    words for a screen reader are the status text; the drawn correction is for
    the eye. labelled=False where the page already names it (Details, under
    "Next sync"): the mark and the correction only."""
    kind, text = status
    label, sep, rest = text.partition(": ")
    if kind != "next" or not sep:
        return marks.line(kind, text)
    fix = booklist.correction(r)
    if fix is None:
        drawn = f"<ins>{marks.INSERT}{e(rest)}</ins>"
    else:
        kept, was, now = fix
        drawn = (f"{e(kept)} " if kept else "") + '<span class="swap">' + (f"<s>{e(was)}</s> " if was else "")
        drawn += f"<ins>{marks.INSERT}{e(now)}</ins></span>"
    if not labelled:
        return f'<div class="act {kind}">{marks.mark(kind)}<span class="sr">{e(text)}</span><span class="fix" aria-hidden="true">{drawn}</span></div>'
    return marks.line(kind, label, f'<span class="sr">: {e(rest)}</span>') + f'<div class="fix" aria-hidden="true">{drawn}</div>'


def hc_cell(r, back: str, status: tuple[str, str]) -> str:
    """The Hardcover column: one status line, one line for the match, and a
    Details button. Everything else lives in the details dialog."""
    href = f"/details/{quote(r['content_id'], safe='')}" + (f"?back={quote(back, safe='')}" if back else "")
    # A book that goes to Hardcover shows its cover there in colour; on the Kobo's side it is grey.
    cover = (
        f'<img class="hccover" src="/cover/{quote(r["content_id"], safe="")}" alt="" width="32" height="48" loading="lazy">'
        if r["image_id"] and r["hc_book_id"] and state.syncs(r)
        else ""
    )
    return (
        mark_html(r, status)
        + edition_line(r)
        + f'<a class="details" href="{href}" aria-label="{e(T["details_of"].format(title=r["title"]))}">{T["details"]}</a>'
        + cover
    )


def hc_link(book_id) -> str:
    return f"https://hardcover.app/id/book/{int(book_id)}"


def details_fragment(r, status: tuple[str, str], back: str) -> str:
    """Everything lastread knows about one book, with the actions: shown in
    the details dialog (JS) or as its own page (no JS)."""
    cid = e(r["content_id"])
    keep = f'<input type="hidden" name="id" value="{cid}"><input type="hidden" name="back" value="{e(back)}">'
    sent = json.loads(r["last_sent"]) if r["last_sent"] else {}
    kind, status = status
    # The id in an address, as the list writes it: a file's name may hold "#" or "?", which would cut the address short.
    at = f"/cover/{quote(r['content_id'], safe='')}"
    cover = f'<img class="cover" src="{at}" alt="" width="48" height="72">' if r["image_id"] else '<span class="cover"></span>'

    def dl(pairs):
        rows = "".join(f"<div><dt>{e(k)}</dt><dd>{v}</dd></div>" for k, v in pairs if v)
        return f"<dl>{rows}</dl>" if rows else ""

    kobo = [
        # The tag says Auto; next to a mode that already says Auto it would say it twice.
        (
            T["col_mode"],
            e(T[r["mode"]])
            + ("" if r["history"] or r["mode"] == "auto" else f' <span class="tag" title="{e(T["new_tip"])}">{T["new_tag"]}</span>'),
        ),
        (T["col_state"], e(T[STATE_LABEL[r["state"] or "kobo"]]) + (f", {e(r['state_date'])}" if r["state_date"] else "")),
        (
            T["d_kobo_status"],
            e({0: T["d_unread"], 1: T["d_reading"], 2: T["d_finished"]}.get(r["status"], ""))
            + (f", {r['percent']}%" if r["percent"] else ""),
        ),
        (T["d_finished_on"], e(fmt_date(r["finished_at"]))),
        (T["d_last_read"], e(fmt_date(r["last_read"]))),
        (T["d_read_time"], e(fmt_dur(r["seconds_read"])) if r["seconds_read"] else ""),
        (T["d_format"], e(T["audio_tag"]) if r["audio"] else ""),
        (T["d_language"], e(r["language"] or "")),
        ("ISBN", e(r["isbn"] or "")),
    ]
    hc = []
    if r["hc_book_id"]:
        hc += [
            (
                T["d_book"],
                f'<a href="{hc_link(r["hc_book_id"])}" target="_blank" rel="noopener noreferrer">{e(r["hc_title"])}</a>'
                f' <span class="muted">{e(T.get("how_" + (r["hc_how"] or ""), ""))}</span>',
            ),
            (
                T["d_edition"],
                (
                    e(r["hc_format"] or T["format_unknown"])
                    + (f", {r['hc_pages']} {T['d_pages']}" if r["hc_pages"] else "")
                    + (f' <span class="muted">{e(T["how_hardcover"])}</span>' if r["hc_edition_by"] == "hardcover" else "")
                )
                if (r["hc_format"] or r["hc_pages"])
                else "",
            ),
        ]
    if sent.get("user_book_id"):
        shelf = e(T["hc_" + sent.get("status", "reading")])
        if sent.get("status") == "reading" and sent.get("progress") is not None:
            shelf += f", {sent['progress']}%"
        if sent.get("finished"):
            shelf += f", {e(fmt_date(sent['finished']))}"
        hc.append((T["d_on_shelf"], shelf))
        hc.append((T["d_last_sync"], e(fmt_dt(sent.get("at")))))
    hc.append((T["d_next_sync"], mark_html(r, (kind, status), labelled=False)))
    if r["hc_error"]:
        hc.append((T["d_error"], f'<span class="err">{e(r["hc_error"])}</span>'))
    actions = []
    if not r["hc_book_id"] and r["hc_how"] in ("uncertain", "none"):
        cands = json.loads(r["hc_candidates"] or "[]")
        opts = "".join(
            f'<option value="{c["book_id"]}|{c.get("pages") or ""}|{e(c["title"])}" title="{e(c["title"])}">'
            f"{e(shorten(c['title'], 60))}, {e(shorten((c['authors'] or [''])[0], 30))}</option>"
            for c in cands
        )
        if opts:
            actions.append(
                f'<form method="post" action="/pick" class="pickrow">{keep}<select name="choice" aria-label="{T["candidates"]}">{opts}</select><button class="solid">{T["use"]}</button></form>'
            )
        else:
            actions.append(f'<p class="muted">{T["no_match"]}</p>')
        actions.append(
            f'<form method="post" action="/research" class="pickrow">{keep}<input type="text" name="q" aria-label="{T["search_hc"]}" placeholder="{T["search_hc_hint"]}"><button>{T["search_btn"]}</button></form>'
        )
    if sent.get("user_book_id"):
        actions.append(
            f'<form method="post" action="/remove" data-confirm="{T["confirm_remove"]}">{keep}<button class="danger">{T["remove_hc"]}</button></form>'
        )
    return (
        f'<header class="dhead">{cover}<div><h2>{e(r["title"])}</h2><p class="author">{e(r["author"])}</p></div></header>'
        f"<section><h3>{T['d_section_kobo']}</h3>{dl(kobo)}</section>"
        f"<section><h3>{T['d_section_hardcover']}</h3>{dl(hc)}</section>"
        + (f'<section class="actions">{"".join(actions)}</section>' if actions else "")
    )


def book_rows(rows, live: bool, quiet: dict, back: str, start: int = 0) -> str:
    """The list's rows: the book, its two switches, and its margin. `start`: where these rows stand
    in the list, so that only the first ones on the page draw their marks in one after another."""
    out = []
    for i, r in enumerate(rows, start=start):
        cid = e(r["content_id"])
        mode_sel = "".join(f'<option value="{m}"{" selected" if m == r["mode"] else ""}>{T[m]}</option>' for m in state.MODES)
        out.append(
            f'<tr id="b-{cid}" class="{"on" if state.syncs(r) else "off"}" style="--d:{min(i - start, 12) * 70}ms" role="row"><td class="book" role="cell">{book_cell(r)}</td>'
            f'<td data-label="{T["col_mode"]}" role="cell"><form method="post" action="/mode"><input type="hidden" name="ids" value="{cid}">'
            f'<input type="hidden" name="back" value="{e(back)}">'
            f'<select name="mode" class="rowmode" aria-label="{e(T["col_mode"])}: {e(r["title"])}">{mode_sel}</select>{NOSCRIPT_SET}</form></td>'
            f'<td data-label="{T["col_state"]}" role="cell">{state_cell(r, back)}</td>'
            f'<td class="hc" data-label="{T["col_hardcover"]}" role="cell"><div>{hc_cell(r, back, booklist.hc_status(r, live, quiet))}</div></td></tr>'
        )
    return "".join(out)


def more_row(total: int, shown: int, size: int, href: str, next_cid: str, rows_href: str) -> str:
    """The end of a list that holds more than is shown: how many of how many, and the next ones.
    Without JS a link to the same view with more of it, landing on the first new book; kobo.js
    adds them to this list instead (rows_href)."""
    left = total - shown
    if left <= 0:
        return ""
    label = T["more_btn"].format(n=size) if left > size else T["more_last"].format(n=left)
    return (
        f'<div class="more"><span class="shown">{T["more_shown"].format(shown=shown, total=total)}</span>'
        f'<a class="morelink" href="{e(href)}#b-{e(next_cid)}" data-rows="{e(rows_href)}">{label}</a></div>'
    )
