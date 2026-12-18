// What the tool answers (`status --json`, `doctor --json`, `books --json`,
// `book --json`, `history --json`, `settings --json`, `update --json`,
// `token --json`, `sync --steps`), as the app reads it. The samples in
// packaging/macos/samples have the same shape: tests/test_app_answers.py
// holds the tool to them, CheckSamples.swift holds these types to them.
//
// Foundation only, so that CI can compile it without the app.

import Foundation

/// The schema this app reads; the tool raises it when a field changes meaning.
let schema = 1

struct Sync: Codable, Equatable, Identifiable {
    let at: String  // ISO 8601, with the offset
    let trigger: String  // "mount", "app", "hand", or "" before there was a history
    let ok: Bool
    let title: String
    let message: String

    var id: String { at + trigger + title }
    var date: Date? { ISO8601DateFormatter().date(from: at) }
}

struct StatusAnswer: Codable {
    let schema: Int
    let version: String
    let mode: String  // "server", "local", or "" before setup
    let server: String
    let folder: String
    let kobo: String?  // where it is mounted, when one is plugged in
    let plugged: Plugged?  // which Kobo that is, and whose; nil from a tool before 0.32
    let lastSync: Sync?
    let syncing: String?  // what started the sync that runs now in another process ("mount", "app", "hand"); "" when none
    var books: Books?  // local mode, once a Kobo was read: the books are on this Mac

    /// The Kobo that is plugged in, as this Mac knows it: nothing is read from one that is not the reader's.
    struct Plugged: Codable, Equatable {
        let id: String  // its name here (kobo-1a2b3c4d), made from its serial number
        let model: String
        let whose: String  // "mine", "other" (someone else's: left alone), or "" when nobody has said yet
    }

    /// The books in counts, for the overview's arrows.
    struct Books: Codable {
        let total: Int
        let on: Int  // switched on
        let next: Int  // what the next sync changes on Hardcover (or, in a dry run, would)
        let needsMatch: Int
        let live: Bool
        let user: String  // the Hardcover account, "" before connecting
        let collection: String  // the collection on the Kobo, "" for none
    }
}

struct Check: Codable, Equatable, Identifiable {
    let group: String
    let what: String
    let state: String  // "ok", "note", "warn", "fail"
    let found: String
    let todo: String
    var action = ""  // what mends it, when the tool can name it (doctor.ACTIONS): the Overview's button

    var id: String { group + what }
}

struct DoctorAnswer: Codable {
    let schema: Int
    let version: String
    let summary: String
    let problems: Int
    let checks: [Check]
}

/// `books --json`: every book with its row and its Details, in the page's
/// words; searching, filtering and sorting happen in the app.
struct BooksAnswer: Codable, Equatable {
    struct Book: Codable, Equatable, Identifiable {
        let id: String
        let title: String
        let author: String
        let cover: String  // the cached thumbnail, "" while there is none
        let new: Bool  // first opened after this tool first saw the Kobo: the Auto tag
        let audio: Bool?  // an audiobook: the Audiobook tag; nil from a tool or server that does not tell them apart
        let percent: Int
        let finished: Bool
        let opened: Bool  // ever opened on the Kobo (not its last read date: the Kobo sets that on unopened books too)
        let facts: [String]  // "37%", "last read 2 Oct 2026", "4 h read"
        let lastRead: String
        var sync: String  // "auto", "on", "off"; var: shown at once while the tool changes it
        let syncs: Bool
        var state: String
        var stateDate: String
        let status: Status
        let correction: [String]  // kept, struck, inserted; [] when the next sync changes nothing on the shelf
        let edition: String
        let stet: Bool  // the edition was chosen on Hardcover: kept as it is
        let filters: [String]
        let details: Details
    }

    struct Status: Codable, Equatable {
        let kind: String  // a mark: "ok", "next", "wait", "warn", "err", "none"
        let text: String
    }

    struct Details: Codable, Equatable {
        struct Candidate: Codable, Equatable {
            let id: Int  // the book on Hardcover
            let title: String
            let author: String
        }

        let kobo: [[String]]  // label, value
        let hardcover: [[String]]
        let link: String
        let candidates: [Candidate]
        let onShelf: Bool
    }

    /// Getting started (start.py): the four steps from a new reader to a live
    /// shelf, the same as above the page's books; nil once live with books.
    struct Start: Codable, Equatable {
        struct Step: Codable, Equatable, Identifiable {
            let key: String  // "connect", "kobo", "books", "live"
            let n: Int
            let title: String
            let text: String
            let state: String  // "done", "now" (the first not done), "later"
            let action: String  // "connect", "server_page", "show_books", "go_live", or ""

            var id: String { key }
        }

        let title: String
        let on: Int  // switched on so far
        let tally: String  // "switched on so far."
        let canGoLive: Bool  // connected: Go live can be chosen
        let steps: [Step]
    }

    /// Once live, the books switched on that wait for you (start.py); nil when none do.
    struct NeedsYou: Codable, Equatable {
        let n: Int
        let match: Int  // without a Hardcover match: the filter Needs a match
        let failed: Int  // not sent at the last sync
        let text: String
    }

    /// One book from your own shelf, as a question (tip.py); nil when no rule finds one.
    struct Tip: Codable, Equatable {
        let id: String
        let rule: String  // "left_off", "wanted", "never_opened"
        let text: String
        var show: String? = nil  // in tips: the selection of Show it is the tip of
    }

    struct Sort: Codable, Equatable {
        let key: String
        let label: String
        let order: [Int]  // places in books
    }

    struct Words: Codable, Equatable {
        struct Group: Codable, Equatable {
            let group: String
            let keys: [[String]]  // key, label
        }

        let filters: [Group]
        let sections: [String]  // Details: on the Kobo, on Hardcover
        let syncs: [[String]]
        let states: [[String]]
        let legend: [[String]]  // mark, what it means
    }

    let schema: Int
    let live: Bool
    let user: String
    var start: Start?  // nil once live; nil also from a server before 0.18.0
    var needsYou: NeedsYou?
    var tip: Tip?  // of the whole shelf: the widget's
    var tips: [Tip]?  // of each selection of Show that has one; nil from a server before 0.29.0
    var books: [Book]
    let sorts: [Sort]
    let words: Words

    /// The tip where a selection of Show is chosen: a book of that selection, so that the line above
    /// the books is about one of them. A server from before 0.29.0 has the whole shelf's tip alone:
    /// shown where its book is in the selection.
    func tip(among show: String) -> (Tip, Book)? {
        let found: Tip?
        if let tips { found = tips.first { $0.show == show } } else { found = tip }
        guard let found, let book = books.first(where: { $0.id == found.id }), book.filters.contains(show) else { return nil }
        return (found, book)
    }
}

/// `book ID ... --json`: the book after a change, and the counts the overview shows.
struct BookAnswer: Codable {
    let schema: Int
    let book: BooksAnswer.Book
    let books: StatusAnswer.Books
    let tip: BooksAnswer.Tip?  // a change can make another book the tip
    let tips: [BooksAnswer.Tip]?
    let start: BooksAnswer.Start?  // and move Getting started on
    let needsYou: BooksAnswer.NeedsYou?
    let large: String?  // with --large-cover: the cover large, "" when there is none
}

struct HistoryAnswer: Codable {
    let schema: Int
    let syncs: [Sync]
}

struct SettingsAnswer: Codable {
    struct Values: Codable {
        let ejectAfterSync: Bool
        let verboseLog: Bool
        let allowUntestedKobo: Bool
        let checkForUpdates: Bool
        let exportTo: String
        let webhookUrl: String
        let toKobo: String  // the folder whose books go on the Kobo at plug-in, "" = none
    }

    let schema: Int
    let mode: String
    let server: String
    let uploadTokenHash: String
    let hardcoverConnected: Bool
    let hardcoverUser: String
    let live: Bool  // local mode: sending to Hardcover, not a dry run
    let settings: Values
}

/// `put --json`: the Kobo that is plugged in, the books in its Lastread folder, and what the call did.
/// Also for a Kobo that is not the reader's: a book handed over by hand is the one thing done with it.
struct PutAnswer: Codable {
    /// A book in the Kobo's Lastread folder (tokobo.in_folder).
    struct OnKobo: Codable, Identifiable, Equatable {
        let name: String
        let size: Int
        let format: String  // "kepub", "epub" or "pdf"

        var id: String { name }
    }

    let schema: Int
    let kobo: StatusAnswer.Plugged?
    let put: [String]  // the names the books got on the Kobo
    let refused: [ToKoboAnswer.Refused]
    let left: Int  // not put: the Kobo is full, or went away
    let whyLeft: String
    let removed: [String]
    let books: [OnKobo]
    let ejected: Bool
}

/// What the preview's pictures show: someone else's Kobo, with two books put on it from here.
let putSample = PutAnswer(
    schema: schema, kobo: StatusAnswer.Plugged(id: "kobo-5e6f7a8b", model: "Kobo Libra Colour", whose: "other"), put: [], refused: [], left: 0,
    whyLeft: "", removed: [],
    books: [
        PutAnswer.OnKobo(name: "Reader for class.pdf", size: 2_411_724, format: "pdf"),
        PutAnswer.OnKobo(name: "The Curious Incident.kepub.epub", size: 611_203, format: "kepub"),
    ],
    ejected: false)

/// `to-kobo --json`: the folder whose books go on the Kobo at plug-in, and what the call did.
struct ToKoboAnswer: Codable {
    struct Refused: Codable {
        let name: String
        let why: String
    }

    /// A book of the folder (tokobo.books).
    struct Book: Codable, Identifiable {
        let name: String  // in the folder, with the folder it is in
        let title: String  // as the book says it; "" when it does not
        let author: String
        let isbn: String
        let kobo: String  // "on" a Kobo, "refused", "waiting" for the next plug-in
        let why: String  // refused: why
        let at: String  // on a Kobo: since when, ISO 8601
        let format: String  // on a Kobo: "kepub" or "epub"
        let ids: [String]  // the Kobo's ids for it: the ids of `books --json`

        var id: String { name }
    }

    let schema: Int
    let folder: String  // "" = none
    let there: Bool
    let books: Int
    let waiting: Int  // of them, the ones no Kobo has had yet
    let refused: [Refused]
    let list: [Book]
    let kepubify: String  // the one that converts, "" = they go as EPUB
    let saved: Bool  // this call changed the folder
    let tooMany: Int  // the folder asked for was not taken: this many books at once; ask, then --yes
    let many: Int
    let collection: String  // the books in the Kobo's Lastread folder: "none", "synced" or "own" (rule P8)
    let collectionName: String  // the name of their own collection
}

struct UpdateAnswer: Codable {
    let schema: Int
    let version: String
    let latest: String  // "" when GitHub never said
    let newer: Bool
    let link: String
    let problem: String  // GitHub did not answer this time
}

/// One line of `sync --steps`: a step as it finishes, or, last, the outcome.
struct StepLine: Codable {
    struct Done: Codable {
        /// A book the sync marked Read on Hardcover: a notification of its own, with its cover.
        struct Finished: Codable {
            let title: String
            let cover: String  // its file, "" without one
        }

        let ok: Bool
        let title: String
        let message: String
        var finished: [Finished]? = nil  // nil from a tool before 0.15.0
    }

    let schema: Int
    let step: String?
    let state: String?
    let text: String?
    let done: Done?
}

/// One line of `token --json`: where to approve (with a code to compare,
/// in the device flow), or, last, how it ended.
struct TokenLine: Codable {
    struct Done: Codable {
        let ok: Bool
        let user: String
        let message: String
    }

    let schema: Int
    let open: String?
    let code: String?
    let done: Done?
}

enum AnswerError: Error {
    case otherSchema(Int)
}

/// An answer of the tool, or nil with why not. A line that is not JSON (a
/// warning on stderr) is not an answer.
func decode<T: Codable>(_ type: T.Type, _ text: String) -> Result<T, Error> {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    do {
        let data = Data(text.utf8)
        let found = try decoder.decode(SchemaOnly.self, from: data).schema
        guard found == schema else { return .failure(AnswerError.otherSchema(found)) }
        return .success(try decoder.decode(T.self, from: data))
    } catch {
        return .failure(error)
    }
}

private struct SchemaOnly: Codable {
    let schema: Int
}

/// An address from the tool's answer, when it is a web page: what the browser may be handed. With a server
/// the answer is the server's, and the Mac would open any other kind of address as well: a file, another app.
func webPage(_ address: String) -> URL? {
    guard let url = URL(string: address), url.scheme?.lowercased() == "https", url.host?.isEmpty == false else { return nil }
    return url
}
