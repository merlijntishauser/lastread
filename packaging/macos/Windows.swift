// Which windows are open, and what the app owes each (Lastread.swift shows
// them). An open window keeps the app running and in the Dock, and is forgotten
// once closed. Six windows each did that by hand, and the update's forgot:
// closing the main window during a download quit the app. A window shown
// through the register cannot. Foundation only: CI runs it, in CheckSamples.swift.

import Foundation

enum WindowName { case main, settings, help, notes, about, update }

final class Register<Window: AnyObject> {
    private var open: [WindowName: (window: Window, closed: () -> Void)] = [:]
    private let keep: () -> Void  // the app waits for one thing more before it quits
    private let release: () -> Void  // and for one thing less
    private let dock: (Bool) -> Void  // a Dock icon and a menu bar, or neither

    init(keep: @escaping () -> Void, release: @escaping () -> Void, dock: @escaping (Bool) -> Void) {
        self.keep = keep
        self.release = release
        self.dock = dock
    }

    subscript(name: WindowName) -> Window? { open[name]?.window }

    /// It opens: the app stays for it, in the Dock. `closed` is what only this window has to tidy.
    func add(_ name: WindowName, _ window: Window, closed: @escaping () -> Void = {}) {
        guard open[name] == nil else { return }  // a name is one window
        open[name] = (window, closed)
        keep()
        dock(true)
    }

    /// It closes: forgotten, tidied, out of the Dock after the last one, and the app waits for it no
    /// longer. A window that says twice that it closes is heard once.
    func remove(_ window: Window) {
        guard let name = open.first(where: { $0.value.window === window })?.key, let was = open.removeValue(forKey: name) else { return }
        was.closed()
        if open.isEmpty { dock(false) }
        release()
    }
}
