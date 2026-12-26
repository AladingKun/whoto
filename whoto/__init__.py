"""
Whoto - group your photo library by the people in it. Runs 100% offline.

  python -m whoto scan  "D:/Photos"      # find faces, then group them
  python -m whoto serve                  # open the web UI to name/fix people
  python -m whoto export "D:/People"     # one folder per named person

Pipeline: SCRFD face detector -> ArcFace embeddings (InsightFace buffalo_l
models, run with onnxruntime) -> Chinese-whispers clustering on a k-NN graph.
Everything is stored in one SQLite file, so scans are incremental and your
names/corrections survive re-scans.

The parts, in the order they build on each other:
  common    shared settings and paths        family    relations between people
  models    face finder and face reader      grouping  faces into people
  images    opening photos                   copies    copies of the same photo
  db        the library database             scan      scanning folders
  paths     photo folders, WSL/Windows       export    a folder per person
  backups   copies of the library            places    where photos were taken
  stats     library statistics               evaluate  testing how well grouping works
  search    understanding a search           look      searching by what a photo shows
  albums    favourite photos                 web       the pages (web/app.py)
  cli       the command line
"""
from importlib import import_module as _import

# Everything is also reachable as whoto.<name> (whoto.recluster, whoto.open_db ...), as it was when Whoto was
# one file, for the tests and for scripts. Modules that depend on others come later.
for _m in ("common", "models", "images", "db", "paths", "backups", "family", "grouping", "copies", "scan",
           "export", "places", "stats", "evaluate", "search", "look", "albums", "web.app", "cli"):
    globals().update({k: v for k, v in vars(_import("." + _m, __name__)).items() if not k.startswith("__")})
del _m, _import
