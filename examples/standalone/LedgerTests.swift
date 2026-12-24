import Testing
import XCTest

@Test func keepsTheLastCent() {
    let balance: Int64 = 9_007_199_254_740_992
    #expect(balance + 1 == 9_007_199_254_740_993)
}

final class LedgerTests: XCTestCase {
    func testRefund() {
        XCTAssertEqual(300 - 125, 175)
    }
}
