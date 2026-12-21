// Original vector artwork rendered at each Finder size.
import AppKit

let dir = URL(fileURLWithPath: CommandLine.arguments[1])
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let n = size * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: n, pixelsHigh: n, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        let matrix = NSAffineTransform()
        matrix.scale(by: CGFloat(n) / 1024)
        matrix.concat()
        let bg = NSBezierPath(roundedRect: NSRect(x: 88, y: 88, width: 848, height: 848), xRadius: 192, yRadius: 192)
        let ink = NSColor(srgbRed: 0.015, green: 0.035, blue: 0.05, alpha: 1)
        NSGradient(starting: ink, ending: NSColor(srgbRed: 0.085, green: 0.17, blue: 0.205, alpha: 1))!.draw(in: bg, angle: 90)
        NSColor.white.withAlphaComponent(0.21).setStroke()
        bg.lineWidth = 5
        bg.stroke()
        let cyan = NSColor(srgbRed: 0, green: 0.90, blue: 1, alpha: 1)
        for side in [-1.0, 1.0] {
            let page = NSBezierPath()
            page.move(to: NSPoint(x: 512, y: 272))
            page.curve(to: NSPoint(x: 512 + side * 292, y: 352),
                       controlPoint1: NSPoint(x: 512 + side * 84, y: 333),
                       controlPoint2: NSPoint(x: 512 + side * 190, y: 356))
            page.line(to: NSPoint(x: 512 + side * 292, y: 544))
            page.lineWidth = 44
            page.lineCapStyle = .round
            page.lineJoinStyle = .round
            NSColor.white.setStroke()
            page.stroke()
        }
        cyan.setFill()
        for (i, height) in [132, 234, 376, 234, 132].enumerated() {
            let h = CGFloat(height)
            let mid = CGFloat(562 + abs(2-i) * 20)
            NSBezierPath(roundedRect: NSRect(x: CGFloat(482 + (i-2)*94), y: mid - h/2, width: 60, height: h), xRadius: 30, yRadius: 30).fill()
        }
        NSGraphicsContext.restoreGraphicsState()
        let name = "icon_\(size)x\(size)" + (scale == 2 ? "@2x" : "") + ".png"
        try bitmap.representation(using: .png, properties: [:])!.write(to: dir.appendingPathComponent(name))
    }
}
