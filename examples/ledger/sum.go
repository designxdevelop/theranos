package main

import (
	"fmt"
	"math"
	"os"
	"strconv"
	"strings"
)

func main() {
	var total int64
	for _, entry := range os.Args[1:] {
		cents, err := strconv.ParseInt(entry, 10, 64)
		if err != nil || strings.HasPrefix(entry, "+") ||
			(cents > 0 && total > math.MaxInt64-cents) ||
			(cents < 0 && total < math.MinInt64-cents) {
			fmt.Fprintln(os.Stderr, "expected integer cents")
			os.Exit(2)
		}
		total += cents
	}
	fmt.Println(total)
}
