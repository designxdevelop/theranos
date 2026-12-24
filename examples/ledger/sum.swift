import Foundation

func reject() -> Never {
    FileHandle.standardError.write(Data("expected integer cents\n".utf8))
    exit(2)
}

var total: Int64 = 0
for entry in CommandLine.arguments.dropFirst() {
    guard !entry.hasPrefix("+"), let cents = Int64(entry) else { reject() }
    let (next, overflow) = total.addingReportingOverflow(cents)
    guard !overflow else { reject() }
    total = next
}
print(total)
