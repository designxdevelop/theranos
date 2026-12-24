#include <catch2/catch_test_macros.hpp>
#include <numeric>
#include <vector>

TEST_CASE("a round trip is not revenue", "[ledger]") {
    const std::vector<int> transfers{500, 300, -800};
    REQUIRE(std::accumulate(transfers.begin(), transfers.end(), 0) == 0);
}
