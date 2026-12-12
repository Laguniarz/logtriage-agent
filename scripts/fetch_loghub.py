"""Downloads a real SSH server log from Loghub for the eval in eval/agent-real/.

Loghub (https://github.com/logpai/loghub) is a collection of real system logs released for
research and education. The file is not committed here; this script fetches it and checks
that it is the expected file. Please cite Loghub if you reuse it:
Zhu et al., "Loghub: A Large Collection of System Log Datasets for AI-driven Log Analytics",
ISSRE 2023.

Usage:  uv run python scripts/fetch_loghub.py
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

URL = "https://raw.githubusercontent.com/logpai/loghub/master/OpenSSH/OpenSSH_2k.log"
TARGET = Path("eval/agent-real/OpenSSH_2k.log")
SHA256 = "1e4912727fa88245113d41b16a0cd25ceadba7f931e1c406542885b91254264f"


def main() -> None:
    if TARGET.exists() and hashlib.sha256(TARGET.read_bytes()).hexdigest() == SHA256:
        print(f"already there: {TARGET}")
        return
    with urllib.request.urlopen(URL, timeout=30) as response:  # noqa: S310 (fixed https URL)
        data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        sys.exit(f"unexpected content (sha256 {digest}), the upstream file has changed")
    TARGET.write_bytes(data)
    print(f"saved {TARGET} ({len(data.splitlines())} lines)")


if __name__ == "__main__":
    main()
