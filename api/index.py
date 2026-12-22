"""Vercel Python entry point: re-export the WSGI app from web.py."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web import application  # noqa: E402

app = application
