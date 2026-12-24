#include <gtest/gtest.h>

TEST(Ledger, AccountForEveryCent) {
    constexpr auto balance = 9007199254740992LL;
    EXPECT_EQ(balance + 1, 9007199254740993LL);
}
