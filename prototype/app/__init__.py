"""BOATS N HOES GPU worker prototype.

Importing the package only installs `missing-packages-v1` (see `app/missing_packages.py`):
a tool started without the project's pinned packages prints how to install them instead of
a traceback. Standard library only, like everything a bare `python3` tool imports.
"""
from . import missing_packages as _missing_packages

_missing_packages.install()
