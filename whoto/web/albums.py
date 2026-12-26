"""Favourite photos: the star on a photo, and what asks before a starred photo is taken away."""

from .. import albums as A


def register(app, S):
    """Add this to the app. S: what the pages share (shared.build)."""
    from flask import jsonify
    _in, body, db, done, memo, snapshot = S._in, S.body, S.db, S.done, S.memo, S.snapshot
    photos = lambda n: f"{n:,} photo{'s' if n != 1 else ''}"

    def starred(d):
        return memo("starred", lambda: A.favourites(d))

    def protected(d):
        """The photos that Clean up never marks on its own."""
        return memo("protected", lambda: A.protected(d))

    def star(d, i):
        """The star on a photo that has one. (The empty ones are put on by favourites.js when you point at a photo.)"""
        return ('<button type="button" class="pstar on" aria-pressed="true" title="Remove from Favourites" aria-label="Remove from Favourites">★</button>'
                if i in starred(d) else "")

    def ask_first(d, ids, forever=False):
        """Before photos go: None, or the question the page has to ask when some of them are protected (apiq in face-menu.js asks
        it, and sends the same again with sure: true). forever: they leave the library, not only to Trash."""
        ids = set(ids)
        if body().get("sure") is True or not ids & protected(d):
            return None
        return jsonify(ask={"n": len(ids), "favs": len(ids & starred(d)), "forever": forever})

    S.starred, S.protected, S.star, S.ask_first = starred, protected, star, ask_first

    def numbers(b):
        """The photos asked for, or None when it isn't a list of numbers."""
        ids = b.get("ids")
        return ids if isinstance(ids, list) and ids and all(type(i) is int for i in ids) else None

    @app.post("/api/photos/favorite")
    def photos_favorite():
        """ids, favorite (true or false: what it should be, so asking twice changes nothing)."""
        d, b = db(), body()
        ids, on = numbers(b), b.get("favorite")
        if ids is None or type(on) is not bool:
            return jsonify(error="These photos aren’t in the library any more. Reload the page."), 400
        found = sum(1 for _ in _in(d, "SELECT id FROM photos WHERE missing_since IS NULL AND id IN (?)", sorted(set(ids))))
        if not found:
            return jsonify(error="These photos aren’t in the library any more. Reload the page.")
        snap = snapshot(d, with_faces=False)
        snap["favs"] = A.set_favourite(d, ids, on)
        n = len(snap["favs"])
        if not n:
            return jsonify(ok=True, n=0, favorite=on)
        label = ("Added to Favourites" if on else "Removed from Favourites") if n == 1 else f"Added {photos(n)} to Favourites" if on else f"Removed {photos(n)} from Favourites"
        return done(d, snap, label, n=n, favorite=on)

    @app.post("/api/photos/marks")
    def photos_marks():
        """How many of these photos have a star."""
        d, ids = db(), numbers(body()) or []
        return jsonify(n=len(set(ids)), favs=len(set(ids) & starred(d)))
