#include <charconv>
#include <iostream>
#include <limits>
#include <string_view>

int main(int argc, char **argv) {
    using bounds = std::numeric_limits<long long>;
    long long total = 0;
    for (int i = 1; i < argc; ++i) {
        std::string_view entry(argv[i]);
        const auto end = entry.data() + entry.size();
        long long cents;
        const auto result = std::from_chars(entry.data(), end, cents);
        if (result.ec != std::errc{} || result.ptr != end ||
            (cents > 0 && total > bounds::max() - cents) ||
            (cents < 0 && total < bounds::min() - cents)) {
            std::cerr << "expected integer cents\n";
            return 2;
        }
        total += cents;
    }
    std::cout << total << '\n';
}
