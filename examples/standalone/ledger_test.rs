fn balance(entries: &[i64]) -> i64 {
    entries.iter().sum()
}

#[test]
fn account_for_every_cent() {
    assert_eq!(balance(&[9_007_199_254_740_992, 1]), 9_007_199_254_740_993);
}
