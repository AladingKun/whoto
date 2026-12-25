"""What kind of picture each photo is (kinds.py): for the filter of Photos and a photo's page, and changing it."""

import numpy as np

from ..kinds import KINDS, guess_kind, guess_kinds, said_kinds, set_kind
from ..look import LookError

NAMES = {"photo": "Photos", "document": "Documents", "receipt": "Receipts and bills", "card": "Cards and IDs", "screenshot": "Screenshots",
         "board": "Whiteboards, slides, QR codes", "meme": "Memes and greeting cards"}
ONE = {"photo": "A photo", "document": "A document", "receipt": "A receipt or bill", "card": "A card or ID", "screenshot": "A screenshot",
       "board": "A whiteboard, slide or QR code", "meme": "A meme or greeting card"}


def register(app, S):
    from flask import jsonify, request
    db, db_path, memo, models_dir = S.db, S.db_path, S.memo, S.models_dir

    def kinds(d, ids):
        """(each photo's kind as its place in KINDS, how many of them were looked at; None: that's turned off). ids: sorted or not.
        What isn't looked at yet, or not surely something else, counts as a photo."""
        def make():
            out, seen, on = np.zeros(len(ids), np.int8), None, S.look_on(d)
            if on:
                try:
                    have, k = guess_kinds(d, db_path, models_dir)
                    if len(have):
                        at = np.minimum(np.searchsorted(have, ids), len(have) - 1)
                        hit = have[at] == ids
                        out[hit], seen = k[at[hit]], int(hit.sum())
                except (LookError, OSError):  # the model isn't there any more
                    pass
            said = said_kinds(d)
            if said:
                who = np.array(sorted(said), np.int64)
                val = np.array([KINDS.index(said[i]) for i in who.tolist()], np.int8)
                at = np.minimum(np.searchsorted(who, ids), len(who) - 1)
                hit = who[at] == ids
                out[hit] = val[at[hit]]
            return out, seen
        return memo(("kinds", len(ids), S.LOOK["done"], S.LOOK["state"]), make)
    S.kinds = kinds

    def kind_of(d, photo):
        """(its kind or None, did you say so?)"""
        r = d.execute("SELECT kind FROM photo_kind WHERE photo_id=?", (photo,)).fetchone()
        if r and r[0] in KINDS:
            return r[0], True
        try:
            return (guess_kind(d, db_path, models_dir, photo) if S.look_on(d) else None), False
        except (LookError, OSError):
            return None, False
    S.kind_of = kind_of

    @app.get("/api/kind")
    def api_kind():
        """For the window: this photo's kind, and whether you said it."""
        k, said = kind_of(db(), request.args.get("id", 0, type=int))
        return jsonify(kind=k, said=said, kinds=list(ONE.items()))

    @app.post("/api/kind")
    def api_set_kind():
        """ids, kind (null: as Whoto sees it)"""
        d, b = db(), S.body()
        k = b.get("kind")
        if k is not None and k not in KINDS:
            return jsonify(error="This doesn't make sense.")
        was = set_kind(d, [int(i) for i in b.get("ids", [])][:100_000], k)
        if not was:
            return jsonify(error="Nothing changed.")
        snap = S.snapshot(d, (), with_faces=False)
        snap["kinds"] = was
        return S.done(d, snap, f"Changed the kind of {len(was):,} photo{'' if len(was) == 1 else 's'}")
