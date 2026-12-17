// CI: signedImage (Signature.swift) on an image, as the app asks it before an
// update is opened. Built and run by the macos-app job:
//
//   swiftc -parse-as-library Signature.swift CheckImage.swift -o check && ./check Lastread-0.33.1.dmg TEAM

import Foundation

@main
struct CheckImage {
    static func main() {
        let given = CommandLine.arguments.dropFirst()
        guard given.count == 2, let image = given.first, let team = given.last else { exit(2) }
        let signed = signedImage(URL(fileURLWithPath: image), team: team)
        print(signed ? "signed by this team" : "refused")
        exit(signed ? 0 : 1)
    }
}
