"""Old installs' launchers call this file by name: it is cloud_bridge with --provider claude."""
import sys

from cloud_bridge import main

if "--provider" not in sys.argv:
    sys.argv += ["--provider", "claude"]
main()
