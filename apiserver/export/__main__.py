"""``python -m apiserver.export``: see apiserver/export/cli.py."""

import os
import sys

# The archive goes to the real standard output. Libraries that print while they are imported (the server's
# configuration does) must not write into it, so standard output is pointed at stderr before anything else loads.
REAL_STDOUT = os.fdopen(os.dup(1), "wb")
os.dup2(2, 1)

from apiserver.export.cli import main  # noqa: E402

sys.exit(main(real_stdout=REAL_STDOUT))
