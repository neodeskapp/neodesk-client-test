// Lists the on-screen windows as tab-separated lines:
// window id, owner pid, owner name (the app's name in the menu bar), window title, bounds.
// Usage: swift windows.swift [owner substring]
import CoreGraphics
import Foundation

let filter = CommandLine.arguments.dropFirst().first?.lowercased()
let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
guard let list = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else {
    exit(1)
}
for w in list {
    let owner = w[kCGWindowOwnerName as String] as? String ?? ""
    if let filter = filter, !owner.lowercased().contains(filter) { continue }
    let id = w[kCGWindowNumber as String] as? Int ?? 0
    let pid = w[kCGWindowOwnerPID as String] as? Int ?? 0
    let title = w[kCGWindowName as String] as? String ?? ""
    let layer = w[kCGWindowLayer as String] as? Int ?? 0
    var bounds = ""
    if let b = w[kCGWindowBounds as String] as? [String: Any] {
        bounds = "\(b["X"] ?? 0),\(b["Y"] ?? 0) \(b["Width"] ?? 0)x\(b["Height"] ?? 0)"
    }
    print("\(id)\t\(pid)\t\(owner)\t\(title)\tlayer=\(layer)\t\(bounds)")
}
