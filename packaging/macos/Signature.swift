// Whose a downloaded disk image is, asked before macOS opens it (Update.swift).
// Apart, so that CI can hold it to the released image and to ones that are
// not (CheckImage.swift).

import Foundation
import Security

/// Whether the disk image carries a Developer ID signature of `team` that covers it as it is now.
func signedImage(_ image: URL, team: String) -> Bool {
    var code: SecStaticCode?
    var requirement: SecRequirement?
    let wanted = "anchor apple generic and certificate leaf[subject.OU] = \"\(team)\""
    guard SecStaticCodeCreateWithPath(image as CFURL, [], &code) == errSecSuccess, let code,
        SecRequirementCreateWithString(wanted as CFString, [], &requirement) == errSecSuccess, let requirement
    else { return false }
    return SecStaticCodeCheckValidity(code, [], requirement) == errSecSuccess
}
