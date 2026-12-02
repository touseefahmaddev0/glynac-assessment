"""uv run python -m app.cli "Northbridge Advisory" write [label]  -> prints a new API key"""
import sys

from . import db

db.init()
print(db.create_key(db.connect(), *sys.argv[1:4]))
