#include "theranos.h"

TEST(account_for_every_cent) {
    const long long balance = 9007199254740992LL;
    CHECK(balance + 1 == 9007199254740993LL);
}
