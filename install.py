#!/usr/bin/env python3
"""Install Déjà Vu for AI coding agents. See skills/deja-vu/scripts/install.py --help."""
import os
import runpy
import sys

sys.argv[0] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills", "deja-vu", "scripts", "install.py")
runpy.run_path(sys.argv[0], run_name="__main__")
