"""Connection to the APM host: login, requests, downloads, console traffic (private package).

session.py holds the one entry point, WebAPISession; the other modules are what it is built from.
"""
from .errors import all_detail_codes, has_detail_code
from .session import Calls, WebAPISession

__all__ = ["Calls", "WebAPISession", "all_detail_codes", "has_detail_code"]
