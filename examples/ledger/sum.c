#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    long long total = 0;
    for (int i = 1; i < argc; ++i) {
        const char *digits = argv[i] + (argv[i][0] == '-');
        char *end;
        errno = 0;
        long long cents = strtoll(argv[i], &end, 10);
        if (*digits < '0' || *digits > '9' || errno || *end ||
            (cents > 0 && total > LLONG_MAX - cents) ||
            (cents < 0 && total < LLONG_MIN - cents)) {
            fputs("expected integer cents\n", stderr);
            return 2;
        }
        total += cents;
    }
    printf("%lld\n", total);
}
