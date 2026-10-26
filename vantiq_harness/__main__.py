"""`python -m vantiq_harness <command>`."""
import sys

from .cli import main

sys.exit(main(sys.argv[1:]))
