import Foundation
import ImageIO
import Vision

struct OcrItem: Codable {
    let text: String
    let confidence: Float
    let x: Double
    let y: Double
    let width: Double
    let height: Double
    let cx: Double
    let cy: Double
}

struct OcrOutput: Codable {
    let width: Int
    let height: Int
    let items: [OcrItem]
}

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

guard CommandLine.arguments.count >= 2 else {
    fail("Usage: vision-ocr <image_path>")
}

let imagePath = CommandLine.arguments[1]
let imageURL = URL(fileURLWithPath: imagePath)
guard FileManager.default.fileExists(atPath: imagePath) else {
    fail("Image not found: \(imagePath)")
}

guard let source = CGImageSourceCreateWithURL(imageURL as CFURL, nil),
      let cgImage = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
    fail("Failed to decode image: \(imagePath)")
}

let imgWidth = cgImage.width
let imgHeight = cgImage.height

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = true
request.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]

let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
do {
    try handler.perform([request])
} catch {
    fail("Vision OCR failed: \(error.localizedDescription)")
}

let observations = request.results ?? []
var items: [OcrItem] = []
items.reserveCapacity(observations.count)

for obs in observations {
    guard let candidate = obs.topCandidates(1).first else { continue }
    let box = obs.boundingBox
    let x = Double(box.origin.x) * Double(imgWidth)
    let y = (1.0 - Double(box.origin.y) - Double(box.size.height)) * Double(imgHeight)
    let w = Double(box.size.width) * Double(imgWidth)
    let h = Double(box.size.height) * Double(imgHeight)
    let cx = x + w / 2.0
    let cy = y + h / 2.0
    items.append(OcrItem(
        text: candidate.string,
        confidence: candidate.confidence,
        x: (x * 100).rounded() / 100,
        y: (y * 100).rounded() / 100,
        width: (w * 100).rounded() / 100,
        height: (h * 100).rounded() / 100,
        cx: (cx * 100).rounded() / 100,
        cy: (cy * 100).rounded() / 100
    ))
}

items.sort { lhs, rhs in
    if abs(lhs.y - rhs.y) > 8.0 {
        return lhs.y < rhs.y
    }
    return lhs.x < rhs.x
}

let output = OcrOutput(width: imgWidth, height: imgHeight, items: items)
let encoder = JSONEncoder()
encoder.outputFormatting = [.withoutEscapingSlashes]
do {
    let data = try encoder.encode(output)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
} catch {
    fail("Failed to encode OCR JSON: \(error.localizedDescription)")
}
