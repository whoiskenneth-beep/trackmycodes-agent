// Renders the trackmy.codes app icon (>_ ● mark on a dark squircle) to a 1024px PNG.
// Usage: swift make_icon.swift <output.png>
import AppKit
import Foundation

let outPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "icon_1024.png"
let S: CGFloat = 1024

func color(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: r, green: g, blue: b, alpha: a)
}

let ink = color(0.914, 0.929, 0.953)      // #e9edf3
let green = color(0.169, 0.831, 0.498)     // #2bd47f
let bgTop = color(0.071, 0.086, 0.106)     // #12161b
let bgBottom = color(0.027, 0.031, 0.039)  // #07080a

let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil, pixelsWide: Int(S), pixelsHigh: Int(S),
    bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
    colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0
)!

NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let ctx = NSGraphicsContext.current!.cgContext

// macOS icon grid: art occupies ~824/1024 with a rounded squircle + drop shadow.
let inset: CGFloat = 100
let rect = NSRect(x: inset, y: inset, width: S - inset * 2, height: S - inset * 2)
let radius = rect.width * 0.2237
let squircle = NSBezierPath(roundedRect: rect, xRadius: radius, yRadius: radius)

// Soft ambient shadow under the icon.
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -18), blur: 48,
              color: NSColor.black.withAlphaComponent(0.55).cgColor)
bgBottom.setFill()
squircle.fill()
ctx.restoreGState()

// Clip to the squircle and paint the gradient body.
ctx.saveGState()
squircle.addClip()
let gradient = NSGradient(colors: [bgTop, bgBottom])!
gradient.draw(in: rect, angle: -90)

// Green bloom in the top-left, echoing the dashboard atmosphere.
let bloom = NSGradient(colors: [green.withAlphaComponent(0.22), green.withAlphaComponent(0.0)])!
let bloomCenter = NSPoint(x: rect.minX + rect.width * 0.26, y: rect.maxY - rect.height * 0.20)
bloom.draw(fromCenter: bloomCenter, radius: 0,
           toCenter: bloomCenter, radius: rect.width * 0.62, options: [])

// Hairline top highlight for a crisp glass edge.
color(1, 1, 1, 0.06).setStroke()
let edge = NSBezierPath(roundedRect: rect.insetBy(dx: 1.5, dy: 1.5), xRadius: radius, yRadius: radius)
edge.lineWidth = 3
edge.stroke()
ctx.restoreGState()

// The >_ ● mark, centered. Logo art-board is 60x44; scale and center it.
let artW: CGFloat = 60, artH: CGFloat = 44
let scale = (rect.width * 0.52) / artW
let drawW = artW * scale, drawH = artH * scale
let originX = rect.midX - drawW / 2
let originY = rect.midY - drawH / 2
// art coordinates are top-down (y=0 top); convert to AppKit bottom-up.
func p(_ x: CGFloat, _ y: CGFloat) -> NSPoint {
    NSPoint(x: originX + x * scale, y: originY + (artH - y) * scale)
}

let lineWidth = 7 * scale

let chevron = NSBezierPath()
chevron.lineWidth = lineWidth
chevron.lineCapStyle = .round
chevron.lineJoinStyle = .round
chevron.move(to: p(11, 9))
chevron.line(to: p(31, 22))
chevron.line(to: p(11, 35))
ink.setStroke()
chevron.stroke()

let underscore = NSBezierPath()
underscore.lineWidth = lineWidth
underscore.lineCapStyle = .round
underscore.move(to: p(36, 36))
underscore.line(to: p(54, 36))
underscore.stroke()

// Green dot with a soft glow.
let dotR = 5 * scale
let dotCenter = p(45, 13)
ctx.saveGState()
ctx.setShadow(offset: .zero, blur: 26 * scale * 0.4,
              color: green.withAlphaComponent(0.9).cgColor)
green.setFill()
NSBezierPath(ovalIn: NSRect(x: dotCenter.x - dotR, y: dotCenter.y - dotR,
                            width: dotR * 2, height: dotR * 2)).fill()
ctx.restoreGState()

NSGraphicsContext.restoreGraphicsState()

guard let data = rep.representation(using: .png, properties: [:]) else {
    FileHandle.standardError.write(Data("Failed to encode PNG\n".utf8))
    exit(1)
}
do {
    try data.write(to: URL(fileURLWithPath: outPath))
    print("Wrote \(outPath)")
} catch {
    FileHandle.standardError.write(Data("Failed to write \(outPath): \(error)\n".utf8))
    exit(1)
}
