"""Descriptions of what the released packages expose, and their snapshots.

The CLI's Rich consoles decide on colour when they are created, which importing the CLI does. The
environment is therefore settled here, before any module of this package imports it.
"""
import os

os.environ["TERM"] = "dumb"
os.environ.pop("FORCE_COLOR", None)
