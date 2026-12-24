const entries = process.argv.slice(2);
if (entries.some(value => !/^-?[0-9]+$/.test(value))) {
  console.error("expected integer cents");
  process.exit(2);
}
console.log(entries.reduce((total, value) => total + BigInt(value), 0n).toString());
