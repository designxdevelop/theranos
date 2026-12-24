import assert from "node:assert/strict";
import test from "node:test";

test("the missing cent", () => {
  assert.equal(9_007_199_254_740_992n + 1n, 9_007_199_254_740_993n);
});
