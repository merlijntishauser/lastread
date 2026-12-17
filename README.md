# Lastread

<img src="src/lastread/web/static/favicon.svg" width="48" alt="" align="right">

Keeps your shelf on [Hardcover](https://hardcover.app) in step with what
you read on a **Kobo e-reader**: which books, how far, finished when. It
works with the Kobo as it comes, with books bought in the **Kobo store**.

Plug the Kobo into your computer and it syncs. Nothing is installed on the
Kobo, and nothing about how you read changes. The short version is at
<https://lastread.app/>.

![A terminal running lastread sync on a made-up shelf: the Kobo is read, three books go to Hardcover, each shown with a line for how far it is read](docs/img/sync.svg)

![The Books page: a list of books, each with how far it is read, a Sync switch, and in the margin what the next sync changes on Hardcover, marked like a proof](docs/img/books.png)

> **Beta.** It has been used daily on one Kobo and one Mac. It can write
> two things to your Kobo, a collection and books from a folder of yours,
> each only if you ask for it; see
> [what is written to the Kobo](#the-collection-on-the-kobo). Read that
> part before you give the collection a name.

An independent project: not affiliated with, endorsed by or sponsored by
Rakuten Kobo or Hardcover.

## What it does

- Reads the Kobo's own database when the Kobo is plugged in. That is the
  only place a stock Kobo keeps your reading; Kobo's cloud has no public
  API.
- Sends **status, progress and dates** to Hardcover for the books you
  switched on. A book you finished becomes *Read* with its date; a book
  you are reading becomes *Currently reading* with how far you are.
- Starts as a **dry run**: it shows what it would send, and sends nothing
  until you say so.
- **Never guesses a match.** A book it cannot place on Hardcover by ISBN,
  or by title and author together, waits for you to choose. A translation
  is placed when Hardcover itself lists its title for the book.
- Takes over what you change on Hardcover (a status, a finish date, an
  edition) instead of overwriting it.
- Can put a **collection** of your synced books on the Kobo. Handy when a
  Kobo account is shared and the device lists everyone's books.
- Keeps your reading minutes, for a dashboard of your own if you have one.

It does not sync highlights, notes or ratings. It does not manage books
either, with one exception: books from a folder of yours (below).

## Two ways to run it

- **On your own computer** (local mode). One reader, no server. A sync
  runs when you plug in the Kobo; a page in your browser shows your books
  when you ask for it.
- **On your own server, for a household** (server mode). Several readers,
  each with their own books and their own Hardcover account, behind the
  sign-in you already have. The computer the Kobo is plugged into sends
  the book list to the server.

Either way it is yours: there is no account with this project and no
service of its own.

## Is this the right tool for you?

There are other good ways to get reading progress onto Hardcover. As far
as their own documentation said on 7 November 2026:

| | What it needs | Choose it when |
|---|---|---|
| **lastread** | A computer to plug the Kobo into. Nothing on the Kobo. | You read Kobo-store books on an unmodified Kobo, or your Kobo's software is too new for the tools below. |
| [NickelHardcover](https://codeberg.org/StrayRose/NickelHardcover) | An add-on installed on the Kobo itself. Its README says firmware 5.x is not supported yet. | Your Kobo's firmware is supported and you are happy to modify the device. It syncs over Wi-Fi without a computer, and also does highlights, notes and reviews. |
| [KOReader with the Hardcover plugin](https://github.com/Billiam/hardcoverapp.koplugin) | KOReader on the device. KOReader cannot open the store's DRM books. | You read your own, DRM-free books in KOReader. |
| [Calibre-Web Automated](https://github.com/crocodilestick/Calibre-Web-Automated) | A Calibre library on a server that the Kobo syncs with, and a Hardcover link on each book. Its guide says it sends read status. | Your books live in Calibre and reach the Kobo from there. |

## What you need

- A Kobo e-reader and its USB cable.
- A Mac, or a Linux computer with a desktop (GNOME, KDE and the like).
- A [Hardcover](https://hardcover.app) account.
- [Homebrew](https://brew.sh) on a Mac, or [uv](https://docs.astral.sh/uv/)
  on any computer, to install the tool.

What has been seen working with a real Kobo:

| | Tested |
|---|---|
| Kobo | Clara Colour, Kobo software 6.0.274403 |
| macOS 27, with a server | daily use since 1 October 2026 |
| macOS 27, local mode | a clean account, from this README: install, sync, uninstall (2 October 2026) |
| Desktop Linux | built and tested without a device; not yet with a real Kobo |

Syncing to Hardcover reads the Kobo and should work on other models and
software. Writing the collection is held back on any Kobo database version
that has not been tried: see below. If it works on yours, please say so in
an issue, with the model and the software version.

## Install and first run, on your own computer

On a Mac, with Homebrew:

```
brew install merlijntishauser/tap/lastread
```

On a Mac with Apple silicon and macOS 15 or newer that takes seconds:
Homebrew fetches a ready-made build. On other Macs it builds from source,
which takes several minutes. On any computer, with uv, which brings the
Python it needs:

```
uv tool install lastread
```

Then, either way:

```
lastread setup
lastread token
lastread open
```

1. **`setup`** makes the trigger that runs a sync when the Kobo is plugged
   in, and says what it did.

   On a Mac it builds a small app, `KoboHardcoverSync.app`, and that app
   needs one permission that macOS does not ask for by itself: **Full Disk
   Access**. System Settings, Privacy & Security, Full Disk Access, the
   plus button, then Cmd+Shift+G and the path `setup` printed. Without it
   the sync cannot read the Kobo. The small app starts the tool from where
   you installed it, so whatever can change your files can use the
   permission through it. The signed Mac app starts only the tool inside
   itself, and does not need this permission.

   On Linux no permission is needed.

2. **`token`** connects the tool to your Hardcover account. It opens
   Hardcover in your browser; you approve there, Hardcover sends the
   browser back to the tool, and that is all. (No browser on this
   computer? `token --code` shows an address and a short code to approve
   from anywhere.) The tool may then read your
   profile name, the catalogue and your library, and change your library,
   and nothing more. The connection is kept in your computer's secret
   store (the Keychain on a Mac) and renews itself. You can end it with
   `token --remove`, or on Hardcover under your authorised apps.

   Would you rather hand it a token you made on Hardcover yourself?
   `lastread token --paste` asks for one and prints a link to
   Hardcover's page for making it, with the four permissions already
   ticked. Such a token stops working on the date you choose there.

3. **Plug in the Kobo** and tap *Connect* on it. The first sync reads your
   books.

4. **`open`** shows them in your browser, under **Getting started**: four
   steps above your books (connect to Hardcover, plug in your Kobo, choose
   your books, go live), each done, the one to do now in blue with its
   button right there. Everything you read before today is listed and
   switched *Off*: choose the books that are yours and switch them *On*.
   Books you open on the Kobo from now on switch on by themselves.

5. Look at what it would send. Fix the books that say *Needs a Hardcover
   match*. Then choose **Go live**, the last step of Getting started. Once
   you are live, the steps go away; when books need you after that, one
   line above the list says how many and why.

On a Mac the app does the same without a terminal: it asks where your
reading goes, and its window starts with the same four steps. Settings,
on the page and in the app, keeps the Hardcover connection on top; the
rest (the list's length, the collection, devices, stats, export, and in
the app the mode, the log and the webhook) is under *Advanced*.

![Choosing the Hardcover book for a title it was not sure about](docs/img/match.png)

## Every day

Plug in the Kobo. A notification says what happened, for example:

> Kobo synced. 8 books updated.

That is all. Nothing runs in between: the sync starts when the Kobo is
mounted and exits when it is done. Run by hand in a terminal
(`lastread sync`), the same sync says what it did, as in the
picture at the top.

Open the page when you want to switch a book on or off, fix a match, set a
finish date, or see why something did not sync.

Someone else's Kobo on your computer is not read as yours. The first time
a Kobo other than your own is plugged in, the sync stops before it reads
anything and asks whose it is. Yours too, and it syncs beside the first.
Not yours, and it is a guest: left alone from then on, except that you can
still put a book on it by hand (`lastread put`, or a drop in the Mac app).

Other commands:

| | |
|---|---|
| `lastread sync` | One sync now, from a terminal: it says each step, then names the books that went to Hardcover. Without a Kobo it still exchanges changes with Hardcover (local mode). `--verbose` also shows the log as it runs. |
| `lastread status` | What is set up, the Kobo it sees, its model and software, the last message. Quick, and never uses the network. |
| `lastread doctor` | Checks everything a sync depends on and says what to do about what is wrong. Changes nothing. |
| `lastread history` | The last syncs on this computer, newest first: when, what started it, and what it said. The last hundred are kept, without book titles. |
| `lastread settings` | This computer's settings. `--set eject_after_sync=true` changes one that is true or false (`eject_after_sync`, `verbose_log`, `allow_untested_kobo`, `check_for_updates`). |
| `lastread update` | Asks GitHub now whether there is a newer version. It only says so. |
| `lastread open` | The page. |
| `lastread token --code` | Connect to Hardcover with a short code to approve, instead of in this computer's browser. |
| `lastread token --remove` | End the connection to Hardcover and go back to dry run. |
| `lastread token --start-over` | You moved to another Hardcover account on purpose: forget what was put on the old account's shelf, so the next sync fills the new one. |
| `lastread export` | Your reading as JSON: every book on the Kobo you or anyone on the account opened, how far, the dates, minutes per day, and what syncs. For a database or a dashboard of your own; it works without Hardcover. `lastread export --output reading.json` writes a file only you can read; add `--every-sync` and that file is written again after every sync, for a dashboard to read. `lastread export --stop` ends that. The page has the same file under Settings, *Your reading as a file*. |
| `lastread webhook` | After every sync that read something new from the Kobo, a POST with JSON to an address of your own: a reading tracker, a database, an automation. https, an optional Bearer token kept in the Keychain, and a test before anything is stored. See [docs/webhook.md](docs/webhook.md). |
| `lastread put FILE...` | Put the EPUBs and PDFs you name on the Kobo that is plugged in, now: your own, or one that is not yours (a guest, which is otherwise left alone). An EPUB goes as kepub when kepubify is there, a PDF as it is. Without a file it lists the Kobo's Lastread folder; `--remove NAME` takes a book out of it, `--eject` ejects when done. In the Mac app: drop the file on the Kobo's bar under *EPUB Folder*. |
| `lastread kobo` | The Kobos this computer knows, and whose each is. The first Kobo you sync is yours. Another one is not read until you have said whose it is: `lastread kobo mine` makes it a second Kobo of yours, `lastread kobo not-mine` has it left alone at every plug-in. `lastread kobo forget ID` has one asked about again. |
| `lastread to-kobo FOLDER` | Put the EPUBs in FOLDER on the Kobo at every plug-in; `--off` stops it. `--collection synced` puts them in the collection of the books that sync, `--collection own` in one of their own (`--name`, Lastread by default); `none` is the default. |
| `lastread uninstall` | Remove the trigger. `--purge` also removes the state and the tokens. |

<img src="docs/img/phone-night.png" alt="The same page on a phone, at night" width="300">

## The collection on the Kobo

Optional. Give the collection a name under Settings and the Kobo gets a
collection holding the books that sync. This is **the only thing this tool
ever writes to your Kobo's database**; the other write is
[books from a folder of yours](#books-bought-elsewhere), as files. Without
a name and without a folder, it writes nothing at all.

What is written, and how:

- Only a collection this tool made itself. A collection of yours is never
  touched, also when it has the same name.
- Only when the list changed.
- In one step that happens completely or not at all.
- After a copy of the Kobo's whole database was saved on your computer.
  The last three copies are kept.
- The collection is the tool's: a book you add to it on the Kobo is taken
  out again. Another name under Settings replaces the old collection at
  the next plug-in; clearing the name removes it.

**A gate comes before all of that.** The Kobo's database says which version
it is. A version nobody has tried is refused: nothing is written, not even
the copy, and the message names the version. Syncing to Hardcover goes on
as usual.

| Kobo software | Database version | Seen working |
|---|---|---|
| 6.0.274403 | 222 | 1 October 2026, one device |

To try another version on purpose, put `allow_untested_kobo = true` in
`config.toml` in the tool's folder. Even then it refuses a database that
lacks a column it writes, or that has one it does not know how to fill in.
If it works, please report the versions.

**Always eject before unplugging** after a notification says the collection
changed.

### If something looks wrong on the Kobo

1. The gentle way: delete the collection on the Kobo itself (*My Books*,
   *Collections*). Your books and your reading are not part of it. Clear
   the name under Settings if you do not want it back.
2. The whole database back, as it was before the write. Plug in the Kobo,
   then on a Mac:

   ```
   cd ~/Library/Application\ Support/lastread/collection/backups
   gunzip -c KoboReader-<date>.sqlite.gz > /Volumes/KOBOeReader/.kobo/KoboReader.sqlite
   ```

   Eject, then unplug. Everything on the device goes back to that moment,
   reading positions included; for Kobo-store books the Kobo fetches the
   newer positions from your account at its next sync.

## Books bought elsewhere

DRM-free books, from a shop that marks its books instead of locking them
or from anywhere else, can go on the Kobo from a folder on your computer:

```sh
lastread to-kobo ~/Books/To\ Kobo
```

At every plug-in, the EPUBs in that folder that this Kobo has not had yet
are copied to a folder `Lastread` on it, and the Kobo lists them after the
eject. Nothing on the Kobo is changed for it: no setting, no add-on, and
not its database. Each book goes on each Kobo once; one you delete on the
Kobo stays deleted, and one you take out of the folder stays on the Kobo.
A book with DRM is not copied, and you are told so: the Kobo could not open
it. Lastread never decrypts anything.

Each book goes on the Kobo as kepub, the Kobo's own way of showing a
book, with its reading statistics and time left in a chapter. That is
[kepubify](https://pgaskin.net/kepubify/)'s work: the Mac app comes with
it, and Homebrew installs it with Lastread. Installed another way, add
kepubify yourself, or the books go as plain EPUBs. It converts a copy on
your computer; your own file stays as it is.

Once you have read in such a book, it syncs like any other: Lastread finds
it on Hardcover by the ISBN in the book's own file, or else in its file name
(`9789044553277.epub`). `lastread to-kobo` says
which folder and how many books wait; `--off` stops it. In the Mac app,
*EPUB Folder* in the sidebar chooses the folder and lists its books, each
with where it is with the Kobo and its Hardcover status; in local mode the
page can choose it too, under Settings, Advanced. Calibre
([calibre-ebook.com](https://calibre-ebook.com)) does the same job and
more, if you would rather use it.

Every rule it follows is written down, each with the test that holds it:
[docs/sync-rules.md](docs/sync-rules.md).

## For a household, on your own server

The server holds the books and the settings of every reader, and talks to
Hardcover for each of them. It has **no login of its own**: it sits behind
a sign-in proxy you already run (forward authentication) and believes the
`Remote-User` and `Remote-Email` headers only from that proxy's address.

```
mkdir lastread && cd lastread
curl -fsSLo docker-compose.yml https://raw.githubusercontent.com/merlijntishauser/lastread/main/examples/docker-compose.example.yml
python3 -c "import base64,os;print('KHS_SECRET_KEY='+base64.urlsafe_b64encode(os.urandom(32)).decode())" > .env
chmod 600 .env && mkdir -p data
docker compose up -d
```

That runs the published image, `ghcr.io/merlijntishauser/lastread`
(amd64 and arm64). Look through `docker-compose.yml` before the last
line: it has two addresses that are yours to fill in. To build the image
yourself, clone the repository and put `build: .` in place of the `image:`
line.

- Set `KHS_TRUSTED_PROXIES` in the compose file to the address your proxy
  connects from. The server refuses to start without it, and answers 403
  to anyone else who sends a `Remote-User` header. Publish the port only
  where the proxy can reach it.
- Have the proxy set **both** `Remote-User` and `Remote-Email`, or remove
  the one it does not set from what a browser sends. The server knows a
  reader by either; a `Remote-Email` the proxy lets through from a browser
  is believed like one it set itself. With Traefik's forward
  authentication, name both under `authResponseHeaders`.
- Open the page through the proxy and press *Start using Kobo Hardcover
  Sync*. The first reader is the admin. Everyone else the proxy lets in
  signs up with one click and starts in dry run.
- Each reader connects to their own Hardcover account under Settings
  (*Connect to Hardcover*: a link and a short code, approved on Hardcover).
  What the server keeps for that is encrypted in the database with
  `KHS_SECRET_KEY`; keep that key out of the data folder and its backups.
- `/upload`, `/collection` and everything under `/api/app/` are for the
  computers that send a Kobo's books, and the Mac app on them: route them
  past the sign-in, because they carry a token of their own. That token
  answers only for the reader whose device it is, and removing the device
  under Settings ends it. `/api/stats/<reader>` gives reading minutes and the current book to
  a dashboard, once that reader made a stats token under Settings.
  Each reader can download their whole shelf as JSON under Settings, *Your
  reading as a file*, behind the sign-in; `lastread export
  --reader NAME`, run on the server, gives the same.

On the computer the Kobo is plugged into:

```
lastread setup --server https://kobo.example.org
```

`setup` makes an upload token, keeps it in the secret store and prints its
SHA-256. Paste that hash on the page, in Getting started above your books
(or later under Settings, Advanced, Devices). The hash
alone cannot upload anything. With `--check` it asks the server first,
and changes nothing when the server does not answer. The address starts
with `https://`; plain http is refused, except to this computer itself. An
upload token is for one server: after a switch to another one, or back to
a server from local mode, paste the new hash there.

Settings of the server, as environment variables: `KHS_DATA`, `KHS_HOST`,
`KHS_TRUSTED_PROXIES`, `KHS_SECRET_KEY`, `KHS_INTERVAL` (seconds between
syncs with Hardcover, 0 for never), `KHS_MAX_UPLOAD_MB`,
`KHS_SNAPSHOT_DAYS`, `KHS_COVER_URL`, `KHS_LOG` (`verbose` for a line per
book in the server's log, with book titles), and `TZ` for the time zone.

## Privacy

There is no telemetry and no account with this project. This is
everything that leaves the computer it runs on.

**To Hardcover**, with your token:

- to find a book: its ISBN, or its title and author. Only for books that
  are switched on, and for a search you type yourself;
- for those books: the status, how far you are, and the dates.

**To Kobo's cover server**: the cover number of each book from the Kobo
store the page shows. The tool fetches the cover once and keeps it; your
browser talks to the tool only. A book you put on the Kobo yourself is not
asked for: its cover comes from its own EPUB, kept on the computer the Kobo
is plugged into, and stays there, also in server mode.

**In server mode, from the computer to your own server**: for every book
on the Kobo, the title, author, ISBN, progress, dates, cover number and
language, its file's kind and playing time (by which an audiobook is
known), and the times books were opened on that Kobo. On a shared Kobo
account that includes the books of the others on the account; each reader
decides which are theirs. With the upload goes a name for the Kobo, made
from its serial number in a way that does not show it, so that the server
keeps two Kobos of yours apart. The server keeps what was uploaded for 90
days.

**Never, in either mode**: the Kobo account's login tokens, the keys of
your books, reviews, wishlist or anything else in the Kobo's database. The
upload is built from a list of what is needed, and the server refuses an
upload that holds more.

**To your own webhook**, if you set one: the book you are reading, the
books that changed in that sync, and your reading minutes, to the address
you gave and nowhere else (no redirect is followed).

**To GitHub, from the Mac app only**: once a day at most, after a sync,
a request for the number of the newest release, so that the app can say
when there is a newer one. Nothing about you or your books goes with it.
It only says so: a new version is downloaded, from its release on
GitHub, when you choose *Install and Restart*. Switch the check off on
the page under Settings, Advanced, This computer. Homebrew and PyPI installations
do not ask.

**Where you ask for it**: `export` writes your reading, titles included,
to the screen or to the file you name (after every sync, if you asked for
that), and nowhere else.

Your connection to Hardcover (or a token you pasted) is kept in your
computer's secret store (local mode) or encrypted in the server's database
(server mode). It is never shown again, never logged, and never put on a
command line. Disconnecting, or connecting again, ends it at Hardcover too.

## Limits worth knowing

- The Kobo has to be plugged into a computer. There is no sync over Wi-Fi.
- Edits you make on Hardcover are seen at the next sync, not at once.
- Finish dates are the Kobo's own, which are in UTC: a book finished just
  after midnight can carry the day before. Set the date on the page when
  it matters.
- Two copies of one book on the Kobo (a sample and the book, two editions):
  the copy you read last speaks for the book on Hardcover.
- Books you put on the Kobo yourself can sync to Hardcover, but are not put
  in the collection.
- An audiobook from the Kobo store is off until you switch it on. It then
  gets its status and dates on an audiobook edition; how far you listened
  is not sent.
- A very large first sync can take more than a day: Hardcover allows 5000
  requests a day. It carries on at the next sync.

The full list is at the end of [docs/sync-rules.md](docs/sync-rules.md).

## When something does not work

Start with `lastread doctor`. It looks at everything a sync
depends on (the setup, the trigger, the Kobo and its database, your
Hardcover token, the collection, the backups), changes nothing, and says
per item what it found and what to do:

```
Your Kobo
  ●  Kobo           Found at /Volumes/KOBOeReader (Kobo Clara Colour, software
                    6.0.274403).
  ●  Database       The Kobo's database can be read: 412 books on it.

Hardcover
  ✗  Hardcover      Hardcover does not accept your token. It has expired, was
                    removed or is not complete: make a new one on Hardcover and
                    put it under Settings.
  ○  Sending        Dry run: the page shows what would be sent, and nothing
                    goes to Hardcover.
                    Go live under Settings when the plan looks right.

1 problem: its line says what to do.
```

In a terminal the marks are coloured as on the page: green for fine, amber
for something that needs you, red for a problem, grey for a note. Piped
into a file or pasted into a bug report, the same lines carry the word
instead (`ok`, `note`, `warning`, `problem`), and `NO_COLOR` switches the
colour off.

The page has the same check under Settings, in the *Check* card. With a
server each side sees its own half: the card on the server's page checks
your token, Hardcover and what was uploaded; `doctor` on the computer
checks the Kobo and whether the server knows that computer.

The log is `agent.log` in the tool's folder:
`~/Library/Application Support/kobo-hardcover-sync/` on a Mac,
`~/.local/share/kobo-hardcover-sync/` on Linux. It holds what happened in
counts and messages, and no book titles. For a line per book, run
`lastread sync --verbose` once, or put `verbose_log = true` in
`config.toml` in that folder to have it for every sync. **A verbose log
contains your book titles**: read it before you share it. Neither log ever
holds a token.

| You see | What to do |
|---|---|
| Nothing happens when the Kobo is plugged in | Tap *Connect* on the Kobo. On a Mac, check that `KoboHardcoverSync.app` has Full Disk Access. Run `lastread sync` in a terminal to see the message. |
| "macOS does not let the tool read the Kobo. Give KoboHardcoverSync.app Full Disk Access ..." | Give the app the permission (step 1 above). If you rebuilt the app, remove its old entry there first and add it again. |
| "The Kobo was unplugged during the sync" | Plug it in again. Nothing on the Kobo was changed; what was already sent to Hardcover stays sent. |
| "The Kobo's database is in use by another program" | Close Calibre, the Kobo desktop app or anything else that reads the Kobo, and plug it in again. |
| "Nothing new." | The Kobo is as it was at the last sync. Read a page and plug it in again. |
| "Hardcover no longer accepts this connection. Connect again under Settings" | The connection was ended on Hardcover, or went unused for six months. Connect again: `lastread token`, or Settings on a server. |
| "Hardcover does not accept your token" | A pasted token expired or was removed. Connect instead (`lastread token`, or Settings), or paste a new one. |
| "Your Hardcover token may not do this (it lacks: ...)" | The token was made without one of the four permissions. Make a new one with the link the tool gives. |
| *Needs a Hardcover match* on a book | Open its Details and choose the right book, or search for it there. |
| "Collection not updated: This Kobo's software has not been tested ..." | Your Kobo's software has not been tried yet. Syncing to Hardcover still works. See [the collection](#the-collection-on-the-kobo). |
| "Something went wrong that this tool did not expect" | A bug. The details are in `agent.log`; please [report it](https://github.com/merlijntishauser/lastread/issues) with the output of `doctor`. |
| "The Hardcover connection is for @new, and your books were put on the shelf of @old" | You connected another Hardcover account than the one your books went to. Nothing was sent or switched off. Connect the old account again; or, if you are moving on purpose, start over on the new one (Settings, or `lastread token --start-over`). |
| "None of the N books this tool put on your Hardcover shelf are on the shelf ..." | The token belongs to another Hardcover account, or you emptied the shelf yourself. Nothing was switched off. Fix the token, or switch those books off on the page. |
| "Hardcover could not be reached" or "Today's number of requests ... is used up" | Nothing is lost. The next sync carries on. |
| The server answers 403 to everything, or does not start | `KHS_TRUSTED_PROXIES` does not name the address your proxy connects from. |

On Linux, a Kobo mounted somewhere unusual is found when `KHS_VOLUMES`
names the folder above it. Without a desktop keyring the tokens are kept in
a file only you can read; `status` says which.

## Uninstall

```
lastread uninstall --purge
brew uninstall lastread        # or: uv tool uninstall lastread
```

Run the first line first: it removes the trigger, and with `--purge` your
books, settings and tokens on this computer. Without `--purge` they stay.

On a Mac, remove the app's entry under Full Disk Access by hand. A
collection it made stays on the Kobo until you delete it there; clearing
its name under Settings before you uninstall removes it at the next
plug-in.

## More to read

- [docs/sync-rules.md](docs/sync-rules.md): every rule, and the test that
  holds it.
- [docs/how-it-works.md](docs/how-it-works.md): the parts, and why it is
  built this way.
- [docs/local-mode.md](docs/local-mode.md): local mode in detail.
- [docs/hardcover-api.md](docs/hardcover-api.md): what Hardcover's API asks
  of a tool like this.
- [docs/webhook.md](docs/webhook.md): the webhook, and the JSON it sends.
- [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md),
  [CHANGELOG.md](CHANGELOG.md).

## What 1.0 would need

This is 0.1: it works for the one household it was built in. Before it is
called 1.0:

- more than one Kobo model and more than one software version confirmed,
  for syncing and for the collection;
- local mode on a Mac and the Linux desktop seen working with real Kobos,
  by more people than its author;
- a season of use without a damaged Kobo database, on more than one
  device;
- Hardcover's API out of beta, or its changes handled as they came.

## AI disclaimer

Yes, LLMs and coding agents are (and will be) used in this project. We
integrate AI carefully and responsibly, and never in a way that compromises
data integrity, privacy, or security.

Please be responsible and transparent when using AI tools, and always put
user privacy and data security first.

When you submit a PR, make sure you fully understand what the code does and
what it might affect. Keep PRs small, and always run the tests before
opening or updating one.

And a small personal note: using AI tools doesn't mean this project didn't
take a lot of time and effort. Built with care, and with real appreciation
for [Hardcover](https://hardcover.app) and the people who build it: a place
for readers that is open enough to let a tool like this exist. And Kobo:
great e-readers, but finally give us a family account!

## Licence

The code, the documentation and the icon are under the [MIT licence](LICENSE).

One kind of file in this repository is not, and keeps its own licence: the
two fonts (SIL Open Font License 1.1). What that means, where their licence
texts are, and the licences of the Python packages installed next to the
tool:
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
