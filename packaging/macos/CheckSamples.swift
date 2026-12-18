// CI: the app's reading of the tool's answers (Model.swift) against the
// samples in packaging/macos/samples, which the tool is held to as well
// (tests/test_app_answers.py). Built and run by the macos-app job:
//
//   swiftc -parse-as-library Model.swift Changelog.swift Turns.swift Windows.swift CheckSamples.swift -o check && ./check samples

import Foundation

@main
struct CheckSamples {
    static func main() throws {
        let folder = URL(fileURLWithPath: CommandLine.arguments.dropFirst().first ?? "samples")
        func text(_ name: String) throws -> String { try String(contentsOf: folder.appendingPathComponent(name), encoding: .utf8) }
        var failed = false
        func check<T>(_ name: String, _ result: Result<T, Error>, _ fine: (T) -> Bool) {
            switch result {
            case .success(let answer) where fine(answer):
                print("ok    \(name)")
            case .success:
                print("wrong \(name): read, but not as expected")
                failed = true
            case .failure(let error):
                print("fail  \(name): \(error)")
                failed = true
            }
        }
        check("status.json", decode(StatusAnswer.self, try text("status.json"))) { $0.lastSync?.date != nil && $0.kobo != nil && $0.plugged?.whose == "mine" }
        check("status-local.json", decode(StatusAnswer.self, try text("status-local.json"))) { $0.books?.needsMatch == 2 && $0.kobo == nil && $0.plugged == nil }
        check("books.json", decode(BooksAnswer.self, try text("books.json"))) {
            $0.books.first?.details.onShelf == true && $0.books.first?.audio == false && $0.sorts.allSatisfy { $0.order == [0] } && $0.words.legend.count == 7
                && $0.start?.steps.map(\.state) == ["done", "done", "done", "now"] && $0.needsYou == nil && $0.tip?.rule == "left_off"
                && $0.tips?.map(\.show) == ["all", "reading", "new", "on"] && $0.tip(among: "reading")?.0.rule == "left_off" && $0.tip(among: "finished") == nil
        }
        check("book.json", decode(BookAnswer.self, try text("book.json"))) {
            $0.book.details.candidates.first?.id == 12345 && $0.books.on == 41 && $0.tip == nil && $0.tips?.isEmpty == true && $0.start == nil && $0.needsYou?.failed == 1
        }
        check("doctor.json", decode(DoctorAnswer.self, try text("doctor.json"))) { !$0.checks.isEmpty }
        check("history.json", decode(HistoryAnswer.self, try text("history.json"))) { $0.syncs.allSatisfy { $0.date != nil } }
        check("settings.json", decode(SettingsAnswer.self, try text("settings.json"))) { !$0.uploadTokenHash.isEmpty }
        let token = try text("token.jsonl").split(separator: "\n").map { decode(TokenLine.self, String($0)) }
        for (n, line) in token.enumerated() {
            check("token.jsonl line \(n + 1)", line) { n == token.count - 1 ? $0.done?.user == "sam" : $0.code == "ABCD-EFGH" }
        }
        check("update.json", decode(UpdateAnswer.self, try text("update.json"))) { $0.newer && !$0.latest.isEmpty }
        check("put.json", decode(PutAnswer.self, try text("put.json"))) {
            $0.kobo?.whose == "other" && $0.books.map(\.format) == ["pdf", "kepub"] && $0.refused.first?.name == "Locked.epub" && !$0.ejected
        }
        check("tokobo.json", decode(ToKoboAnswer.self, try text("tokobo.json"))) { $0.refused.first?.name == "Locked.epub" && $0.tooMany == 0 && $0.list.map(\.kobo) == ["on", "refused", "waiting"]
            && $0.collection == "own" && $0.collectionName == "Lastread" }
        let lines = try text("steps.jsonl").split(separator: "\n").map { decode(StepLine.self, String($0)) }
        for (n, line) in lines.enumerated() {
            check("steps.jsonl line \(n + 1)", line) { n == lines.count - 1 ? $0.done?.finished?.first?.title == "Blindness" : $0.step != nil }
        }
        if case .success = decode(HistoryAnswer.self, #"{"schema": 2, "syncs": []}"#) {
            print("wrong another schema: read as if it were this one")
            failed = true
        } else {
            print("ok    another schema: refused")
        }
        // Release Notes (Changelog.swift) read the repository's own CHANGELOG.md, which build.sh puts in the app.
        let root = folder.absoluteURL.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()  // samples, macos, packaging
        let changelog = try String(contentsOf: root.appendingPathComponent("CHANGELOG.md"), encoding: .utf8)
        let notes = changelogReleases(changelog)
        let sample = """
        ## Unreleased

        Nothing yet.

        ## 1.2.0 - 2026-12-01

        A paragraph
        on two lines.

        ### Fixed

        - **One** thing,
          wrapped.
        - Two:
          - nested,
            wrapped too.

        ## 1.1.0 - 2026-11-30

        ### Added

        - Three.
        """
        let read = changelogReleases(sample, count: 1)
        let expected = [Release(version: "1.2.0", date: "2026-12-01", parts: [
            .init(heading: "", items: [.init(level: -1, text: "A paragraph on two lines.")]),
            .init(heading: "Fixed", items: [.init(level: 0, text: "**One** thing, wrapped."), .init(level: 0, text: "Two:"), .init(level: 1, text: "nested, wrapped too.")]),
        ])]
        if read == expected {
            print("ok    a changelog: its parts, items, nesting and wrapped lines")
        } else {
            print("wrong a changelog: read as \(read)")
            failed = true
        }
        if notes.count > 3, notes.allSatisfy({ !$0.parts.isEmpty && $0.parts.allSatisfy { !$0.items.isEmpty } && $0.version.first?.isNumber == true }),
           notes.contains(where: { $0.parts.contains { $0.items.contains { $0.level == 1 } } }) {
            print("ok    CHANGELOG.md: \(notes.count) releases, the newest \(notes[0].version)")
        } else {
            print("wrong CHANGELOG.md: \(notes.count) releases, not as expected")
            failed = true
        }
        // Which answer for the list of books the window shows (Turns.swift), around the changes made in it.
        func turns(_ name: String, _ fine: (inout BooksTurns) -> Bool) {
            var turns = BooksTurns()
            if fine(&turns) {
                print("ok    the list of books: \(name)")
            } else {
                print("wrong the list of books: \(name)")
                failed = true
            }
        }
        turns("an answer is shown") { t in
            let one = t.ask()
            return t.answered(one, covers: false) == .show
        }
        turns("only the last question's answer is shown, and the covers are asked for again") { t in
            let covers = t.ask(), plain = t.ask()
            return t.answered(plain, covers: false) == .show && t.answered(covers, covers: true) == .askAgain
        }
        turns("a change with no question open needs no new list") { t in
            t.began()
            return t.ended() == .fine
        }
        turns("a list asked for before a change is not shown after it, and is asked for again") { t in
            let before = t.ask()
            t.began()
            guard t.ended() == .ask(covers: false) else { return false }
            let after = t.ask()
            return t.answered(before, covers: false) == .leave && t.answered(after, covers: false) == .show
        }
        turns("a list that comes during a change is not shown, and is asked for again after it") { t in
            t.began()
            let during = t.ask()
            return t.answered(during, covers: false) == .leave && t.ended() == .ask(covers: false)
        }
        turns("covers that come during a change are asked for again after it, not at once") { t in
            let covers = t.ask()
            t.began()
            guard t.answered(covers, covers: true) == .leave, t.ended() == .ask(covers: true) else { return false }
            let again = t.ask()
            t.began()  // and once: the next change does not ask for them
            return t.answered(again, covers: true) == .leave && t.ended() == .ask(covers: true)
                && t.answered(t.ask(), covers: true) == .show && { t.began(); return t.ended() == .fine }()
        }
        turns("covers passed by a newer list, coming during a change, are not lost") { t in
            let covers = t.ask(), plain = t.ask()
            guard t.answered(plain, covers: false) == .show else { return false }
            t.began()
            return t.answered(covers, covers: true) == .leave && t.ended() == .ask(covers: true)
        }
        turns("after changes at the same time the list is asked for once, when the last one is in") { t in
            t.began()
            t.began()
            guard t.ended() == .wait, t.ended() == .ask(covers: false) else { return false }
            let list = t.ask()
            guard t.answered(list, covers: false) == .show else { return false }
            t.began()
            return t.ended() == .fine
        }
        // The register of open windows (Windows.swift): each keeps the app, and the Dock icon, until it is closed.
        do {
            final class Pane {}  // stands in for a window
            var kept = 0  // what the app waits for before it quits
            var inDock = false
            var tidied: [String] = []
            let open = Register<Pane>(keep: { kept += 1 }, release: { kept -= 1 }, dock: { inDock = $0 })
            func windows(_ name: String, _ fine: Bool) {
                print("\(fine ? "ok   " : "wrong") windows: \(name)")
                if !fine { failed = true }
            }
            let main = Pane()
            let update = Pane()
            open.add(.main, main) { tidied.append("main") }
            open.add(.update, update) { tidied.append("update") }
            windows("each one that is open keeps the app, in the Dock", kept == 2 && inDock && open[.update] === update)
            open.remove(main)
            windows("the update's keeps the app when the main one closes", kept == 1 && inDock && open[.main] == nil && tidied == ["main"])
            open.remove(main)
            windows("one that says twice that it closes is counted once", kept == 1 && tidied == ["main"])
            open.remove(update)
            windows("after the last one the app is let go, out of the Dock", kept == 0 && !inDock && tidied == ["main", "update"])
            open.add(.main, main)
            open.add(.main, Pane())
            windows("a name is one window", kept == 1 && open[.main] === main)
        }
        // Open on Hardcover: a web page, and no other kind of address the answer could hold (Model.swift).
        for (address, opens) in [
            ("https://hardcover.app/id/book/77", true), ("HTTPS://hardcover.app/id/book/77", true), ("", false), ("http://hardcover.app/", false),
            ("file:///Applications/Calculator.app", false), ("lastread://now", false), ("https:", false), ("hardcover.app", false),
        ] where (webPage(address) != nil) != opens {
            print("wrong a link: \(address) \(opens ? "does not open" : "opens")")
            failed = true
        }
        exit(failed ? 1 : 0)
    }
}
