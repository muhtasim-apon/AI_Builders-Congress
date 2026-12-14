"""Remove k6's `setup_data` from --summary-export files (D-056).

k6 copies whatever setup() returned into the summary. Our setup() returns demo-session cookies and
CSRF tokens, which must never be written to runs/ (it can be committed). Metrics stay untouched.
Usage: python tests/load/scrub_summary.py runs/load/*.json
"""

import json
import sys
from pathlib import Path


def scrub(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "setup_data" not in data:
        return False
    data["setup_data"] = "removed: held session cookies"
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return True


if __name__ == "__main__":
    for name in sys.argv[1:]:
        print(f"{name}: {'scrubbed' if scrub(Path(name)) else 'clean'}")
