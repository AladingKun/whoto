"""Changing a photo's date, place and caption, and writing that into the photo files (metadata.py)."""

import os
import threading

from .. import exiftool, metadata as M
from ..db import connect_db
from ..places import nice_date, place_names
from .icons import ic


def about(taken, prec):
    """A date in words; if only the month or year is known: "About July 1998"."""
    if prec in ("month", "year") and taken:
        return "About " + (nice_date(taken).split(",")[0].split(" ", 2)[2] if prec == "month" else taken[:4])
    return nice_date(taken)


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify, request
    from markupsafe import escape
    _in, body, db, db_path, done, page, pager, pg_arg, snapshot = S._in, S.body, S.db, S.db_path, S.done, S.page, S.pager, S.pg_arg, S.snapshot
    JOB = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "ok": 0, "bad": {}}
    S.META, S.about = JOB, about
    lock = threading.Lock()
    plural = lambda n, w="photo": f'{n:,} {w}{"" if n == 1 else "s"}'

    def ids_of(b, most=100_000):
        return list(dict.fromkeys(int(i) for i in b.get("ids", [])))[:most]

    @app.post("/api/meta/get")
    def meta_get():
        """What the edit window starts with. For one photo also: where the nearest photo of that day was."""
        d = db()
        ids = ids_of(body())
        rows = {r[0]: r for r in _in(d, "SELECT p.id, p.path, p.taken, g.lat, g.lon, g.place FROM photos p LEFT JOIN photo_gps g ON g.photo_id=p.id WHERE p.id IN (?)", ids[:50])}
        out = []
        for i in ids[:50]:
            if i not in rows:
                continue
            _, path, taken, lat, lon, place = rows[i]
            e = M.edit_of(d, i) or {}
            out.append({"id": i, "file": os.path.basename(path), "taken": taken, "prec": e.get("prec") or "", "lat": lat, "lon": lon, "place": place or "",
                        "caption": e.get("caption"), "edited": bool(e) and any(e[k] for k in ("taken", "place_set")) or e.get("caption") is not None})
        near = None
        if len(ids) == 1 and out:
            o = out[0]
            if o["caption"] is None:
                o["caption"] = M.caption_in(rows[ids[0]][1])
            if o["lat"] is None and (o["taken"] or "")[:4].isdigit() and not o["prec"]:
                r = d.execute("SELECT p.id, g.lat, g.lon, g.place, (julianday(p.taken)-julianday(?))*1440 m FROM photos p JOIN photo_gps g ON g.photo_id=p.id "
                              "WHERE g.lat IS NOT NULL AND p.taken>=? AND p.taken<? ORDER BY ABS(m) LIMIT 1", (o["taken"], o["taken"][:10], o["taken"][:10] + "~")).fetchone()
                if r and r["m"] is not None and abs(r["m"]) <= 180:
                    near = {"id": r["id"], "lat": r["lat"], "lon": r["lon"], "place": r["place"] or "", "min": round(abs(r["m"])), "before": r["m"] < 0}
        return jsonify(photos=out, n=len(ids), near=near, tool=bool(exiftool.find()), mb=round(exiftool.SIZE / 1e6))

    @app.route("/api/places/find")
    def places_find():
        return jsonify(M.find_place(db(), request.args.get("q", ""), S.places_dir))

    @app.route("/api/places/name")
    def places_name():
        """The closest town to a point on the map."""
        try:
            la, lo = float(request.args["lat"]), float(request.args["lon"])
            return jsonify(name=place_names([(la, lo)], S.places_dir)[0])
        except (KeyError, ValueError, OSError, IndexError):
            return jsonify(name="")

    @app.post("/api/meta/set")
    def meta_set():
        """date: {set, prec} or {shift: seconds}; place: {lat, lon} or false; caption: text; write: into the files too."""
        d, b = db(), body()
        ids, kw, what = ids_of(b), {}, []
        try:
            t = b.get("date") or {}
            if t.get("set"):
                prec = t.get("prec") if t.get("prec") in ("month", "year") else ""
                kw.update(date=M.parse_date(t["set"], prec), prec=prec)
            elif t.get("shift"):
                kw["shift"] = max(-10 ** 10, min(int(t["shift"]), 10 ** 10))
            if t:
                what.append("date")
            p = b.get("place")
            if p is False:
                kw["place"] = False
            elif p:
                la, lo = float(p["lat"]), float(p["lon"])
                if not (abs(la) <= 90 and abs(lo) <= 180):
                    raise ValueError("This place doesn't make sense.")
                try:
                    name = place_names([(la, lo)], S.places_dir)[0]
                except OSError:
                    name = str(p.get("name") or "")[:200] or None
                kw["place"] = (la, lo, name)
            if p is not None:
                what.append("place")
            if b.get("caption") is not None:
                kw["caption"] = str(b["caption"])
                what.append("caption")
        except (ValueError, TypeError, KeyError) as e:
            return jsonify(error=str(e) if isinstance(e, ValueError) and "sense" in str(e) else "This doesn't make sense.")
        if not kw:
            return jsonify(error="Nothing changed.")
        rows, n = M.change(d, ids, **kw)
        if not n:
            return jsonify(error="Nothing changed.")
        snap = snapshot(d, (), with_faces=False)
        snap["meta"] = rows
        r = done(d, snap, f"Changed the {what[0] if len(what) == 1 else 'details'} of {plural(n)}")
        if b.get("write"):
            start(ids)
        return r

    @app.post("/api/meta/reset")
    def meta_reset():
        d = db()
        rows, n = M.reset(d, ids_of(body()))
        if not n:
            return jsonify(error="Nothing changed.")
        snap = snapshot(d, (), with_faces=False)
        snap["meta"] = rows
        return done(d, snap, f"Put back the details of {plural(n)}")

    # ---- into the files, in the background
    def waiting(d):
        """The photos whose file doesn't have the edit yet, latest first."""
        q = d.execute(f"SELECT {', '.join(M.EDIT_COLS)} FROM photo_edits ORDER BY time DESC, photo_id DESC")
        return [e for e in (dict(zip(M.EDIT_COLS, r)) for r in q) if M.pending(e)]
    S.edits_waiting = waiting

    def start(ids):
        with lock:
            if JOB["state"] == "running":
                JOB.setdefault("more", []).extend(ids)  # they come right after
                return
            JOB.update(state="running", text="Starting …", done=0, total=len(ids), stop=False, ok=0, bad={}, more=[])
        threading.Thread(target=run, args=(ids,), daemon=True).start()

    def run(ids):
        con = connect_db(db_path)
        try:
            if not exiftool.find():
                JOB.update(text="Getting ExifTool (once) …", total=exiftool.SIZE)
                exiftool.download(lambda a, n: JOB.update(done=a))

            def prog(i, n):
                JOB.update(done=i, total=n, text=f"Writing into photo files: {i:,} of {n:,}")
            while True:
                ok, bad = M.write_all(con, ids, prog, lambda: JOB["stop"])
                JOB["ok"] += ok
                JOB["bad"].update(bad)
                with lock:
                    ids, JOB["more"] = JOB["more"], []
                    if not ids or JOB["stop"]:
                        n, m = JOB["ok"], len(JOB["bad"])
                        JOB.update(state="stopped" if JOB["stop"] else "done",
                                   text=f"Written into {plural(n, 'photo file')}." + (f" {plural(m, 'photo file')} couldn’t be written." if m else ""))
                        return
        except Exception as e:
            JOB.update(state="error", text=f"Writing into the files stopped: {e}")
        finally:
            con.close()

    @app.post("/api/meta/write")
    def meta_write():
        b = body()
        ids = ids_of(b) or [e["photo_id"] for e in waiting(db())]
        if not ids:
            return jsonify(error="Everything is in the files already.")
        start(ids)
        return jsonify(ok=True)

    @app.post("/api/meta/stop")
    def meta_stop():
        JOB["stop"] = True
        return jsonify(ok=True)

    @app.route("/edits")
    def edits():
        """What you changed: waiting to be written into the files, and written."""
        d = db()
        wait = {e["photo_id"] for e in waiting(d)}
        every = [dict(zip(M.EDIT_COLS, r)) for r in d.execute(f"SELECT {', '.join(M.EDIT_COLS)} FROM photo_edits ORDER BY time DESC, photo_id DESC")]
        tab = "written" if request.args.get("tab") == "written" else "wait"
        lists = {"wait": [e for e in every if e["photo_id"] in wait], "written": [e for e in every if e["photo_id"] not in wait]}
        rows, pg, per = lists[tab], pg_arg(), 100
        paths = dict(tuple(r) for r in _in(d, "SELECT id, path FROM photos WHERE id IN (?)", [e["photo_id"] for e in rows[(pg - 1) * per: pg * per]]))
        cards = []
        for e in rows[(pg - 1) * per: pg * per]:
            i, path = e["photo_id"], paths.get(e["photo_id"], "")
            ch = []
            if e["taken"]:
                ch.append(f'<div>{ic("calendar", 15)}<s><span>{escape(nice_date(e["orig_taken"]))}</span></s> → <b>{escape(about(e["taken"], e["prec"]))}</b></div>')
            if e["place_set"]:
                was = f'<s class="notr">{escape(e["orig_place"] or "")}</s>' if e["orig_place"] else "<s>No place</s>"
                ch.append(f'<div>{ic("map", 15)}{was} → ' + (f'<b class="notr">{escape(e["place"] or "%.4f, %.4f" % (e["lat"], e["lon"]))}</b></div>'
                                                             if e["place_set"] == M.SET else "<b>No place</b></div>"))
            if e["caption"] is not None:
                ch.append(f'<div>{ic("pen", 15)}<b class="notr">{escape(e["caption"])}</b></div>' if e["caption"] else f'<div>{ic("pen", 15)}<b>No caption</b></div>')
            if not ch:
                ch.append("<div>Back to how it was, but the file still has the change.</div>")
            err = JOB["bad"].get(i) or (M.why_not(path) if tab == "wait" else None)
            cards.append(f'<div class="erow" data-eid="{i}"><a href="/photo/{i}" data-view="{i}"><img loading="lazy" src="/thumb/{i}.jpg" alt=""></a><div class="echg">'
                         f'<div class="muted notr">{escape(os.path.basename(path))}</div>{"".join(ch)}' + (f'<div class="eerr">{escape(err)}</div>' if err and tab == "wait" else "")
                         + f'</div><button onclick="metaEdit([{i}])">Edit…</button>'
                         + ('<button onclick="metaReset([%d])">Back to the original</button>' % i if e["taken"] or e["place_set"] or e["caption"] is not None else "") + "</div>")
        n = len(lists["wait"])
        tabs = "".join(f'<a href="/edits{q}" class="{"on" if k == tab else ""}">{t} <span class="muted">{len(lists[k]):,}</span></a>'
                       for k, t, q in (("wait", "Only in Whoto", ""), ("written", "In the files too", "?tab=written")))
        act = (f'<div class="bar"><button class="pri" onclick="metaWrite(null,{n})">{ic("folder", 16)}<span>Write into {plural(n, "photo file")}…</span></button></div>'
               if tab == "wait" and n else "")
        body_ = (f'<h1>Changed dates, places and captions</h1><div class="tabs">{tabs}</div>'
                 + ('<p class="muted">Whoto shows these everywhere. Other programs, like Google Photos or Lightroom, only see them once they are in the photo files.</p>' if tab == "wait" else
                    '<p class="muted">Other programs see these too. “Back to the original”, then writing once more, makes the file exactly what it was.</p>')
                 + act + (f'<div class="elist">{"".join(cards)}</div>' + pager(pg, len(rows), per, "/edits" + ("?tab=written" if tab == "written" else "")) if rows else
                          '<p class="muted">Nothing here. Change a photo’s date or place with the Edit button in the viewer.</p>'))
        return page("Changed details", body_, "edits")
