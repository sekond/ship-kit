"""Write tests/durations.json from the output of `pytest --durations=0 --durations-min=0`."""
import json
import re
import sys
from pathlib import Path

d: dict[str, float] = {}
for line in Path(sys.argv[1]).read_text().splitlines():
    m = re.match(r"^([0-9.]+)s (?:call|setup|teardown)\s+(.+?)\s*$", line)
    if m and "::" in m.group(2):
        d[m.group(2)] = round(d.get(m.group(2), 0.0) + float(m.group(1)), 2)
out = Path(__file__).with_name("durations.json")
out.write_text(json.dumps(dict(sorted(d.items())), indent=0) + "\n")
print(f"{len(d)} tests, {round(sum(d.values()))} s in {out}")
