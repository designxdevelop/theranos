fn main() {
    let total = std::env::args().skip(1).try_fold(0_i64, |sum, entry| {
        if entry.starts_with('+') {
            return None;
        }
        sum.checked_add(entry.parse::<i64>().ok()?)
    });
    match total {
        Some(cents) => println!("{cents}"),
        None => {
            eprintln!("expected integer cents");
            std::process::exit(2);
        }
    }
}
