"""Add signed integer cents without going through a float."""
import re
import sys

entries = sys.argv[1:]
if not all(re.fullmatch(r"-?[0-9]+", value) for value in entries):
    print("expected integer cents", file=sys.stderr)
    sys.exit(2)
print(sum(map(int, entries)))
