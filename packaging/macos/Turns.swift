// Which answer for the list of books the window shows (Window.swift). The tool
// is asked in the background, and a Sync, a State or a match set meanwhile is
// not in a list it read before: shown after all, that list put the old value
// back. Foundation only: CI runs it, in CheckSamples.swift.

import Foundation

struct BooksTurns {
    /// What to do with an answer: show it, ask for the covers again now, or leave it.
    enum Answered: Equatable { case show, askAgain, leave }
    /// After a change: nothing more, other changes are still under way, or ask for the list again.
    enum Ended: Equatable { case fine, wait, ask(covers: Bool) }

    private var last = 0  // the last question for the list: only its answer is shown
    private var changes = 0  // changes the tool is making now
    private var open = false  // the list is still to come: asked for, or its answer left because of a change
    private var coversLeft = false  // the answer left had the covers with it

    /// The list is asked for: the question's number, for `answered`.
    mutating func ask() -> Int {
        last += 1
        open = true
        return last
    }

    /// The covers take long, so they can come after a newer list without them: asked for again then.
    mutating func answered(_ turn: Int, covers: Bool) -> Answered {
        guard changes == 0 else {  // read before the change, or in the middle of it: `ended` has it asked again
            if covers {
                open = true
                coversLeft = true
            }
            return .leave
        }
        guard turn == last else { return covers ? .askAgain : .leave }
        open = false
        return .show
    }

    /// A change goes to the tool.
    mutating func began() {
        if changes > 0 { open = true }  // two at once: the answer of one may not have the other yet
        changes += 1
    }

    /// Its answer is there. A list still on its way may be from before it.
    mutating func ended() -> Ended {
        changes -= 1
        guard changes == 0 else { return .wait }
        guard open else { return .fine }
        defer { coversLeft = false }
        return .ask(covers: coversLeft)
    }
}
