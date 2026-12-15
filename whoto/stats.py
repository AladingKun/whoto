"""Library statistics (python -m whoto stats)."""

from .db import get_settings, open_db
from .grouping import find_suggestions


def cmd_stats(args):
    db = open_db(args.db)
    one = lambda q: db.execute(q).fetchone()[0]
    print(f"Database:        {args.db}")
    print(f"Photos:          {one('SELECT COUNT(*) FROM photos'):,}  ({one('SELECT COUNT(*) FROM photos WHERE error IS NOT NULL'):,} unreadable)")
    print(f"Faces:           {one('SELECT COUNT(*) FROM faces'):,}")
    print(f"Named people:    {one('SELECT COUNT(*) FROM persons WHERE name IS NOT NULL'):,}")
    print(f"Unnamed groups:  {one('SELECT COUNT(*) FROM persons WHERE name IS NULL'):,}")
    print(f"Ungrouped faces: {one('SELECT COUNT(*) FROM faces WHERE person_id IS NULL'):,}")
    print(f"Same person?:    {len(find_suggestions(db)):,} questions waiting")
    print(f"Settings:        {get_settings(db)}")
