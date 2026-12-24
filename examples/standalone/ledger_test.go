package ledger

import "testing"

func TestEveryCent(t *testing.T) {
	var balance int64 = 9_007_199_254_740_992
	if balance+1 != 9_007_199_254_740_993 {
		t.Fatal("missing a cent")
	}
}
