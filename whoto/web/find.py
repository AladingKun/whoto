"""Search: photos by a sentence with names, places and dates (search.py), and by what they show (look.py)."""

import copy
import time
from pathlib import Path
from urllib.parse import quote

import numpy as np

from ..db import connect_db, face_data
from ..look import DOWNLOAD_MB, FILES, look_at_photos, look_dir, look_for, look_todo, LookError
from ..models import pick_providers
from ..places import nice_date, other_place_names
from ..search import in_dates, month_names, parse, place_words
from .icons import ic
from .langs import LANGS


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify, request
    from markupsafe import escape
    import calendar
    import threading
    by_time, db, db_path, JOB, memo = S.by_time, S.db, S.db_path, S.JOB, S.memo
    models_dir, page, pager, per_arg, pg_arg = S.models_dir, S.page, S.pager, S.per_arg, S.pg_arg
    photo_grid, photo_order, pick_covers, state = S.photo_grid, S.photo_order, S.pick_covers, S.state
    MONTHS = month_names(LANGS.values())

    # ---- looking at the photos, in the background
    LOOK = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False}
    S.LOOK = LOOK
    look_lock = threading.Lock()

    def look_on(d):
        return (d.execute("SELECT v FROM meta WHERE k='look'").fetchone() or [""])[0] == "on"

    def run_look():
        con = connect_db(db_path)
        try:
            def prog(text, done, total):
                LOOK.update(text=text, done=done, total=total)
                while JOB["state"] == "running" and not LOOK["stop"]:  # a scan needs the graphics card too: it goes first
                    LOOK["text"] = "Waiting for the scan to finish …"
                    time.sleep(1)
            look_at_photos(con, db_path, models_dir, prog, lambda: LOOK["stop"])
            LOOK.update(state="stopped" if LOOK["stop"] else "done", text="")
        except LookError as e:
            LOOK.update(state="error", text=str(e))
        except Exception as e:
            LOOK.update(state="error", text=f"Looking at the photos stopped: {type(e).__name__}: {e}")
        finally:
            con.close()

    def look_start():
        with look_lock:
            if LOOK["state"] == "running":
                return
            LOOK.update(state="running", text="Starting …", done=0, total=0, stop=False)
        threading.Thread(target=run_look, daemon=True).start()

    def look_watch():
        """New photos are looked at too: a minute after the start, then after every scan."""
        seen = None
        while True:
            time.sleep(60)
            try:
                con = connect_db(db_path)
                try:
                    if look_on(con) and JOB["state"] != "running" and LOOK["state"] not in ("running", "stopped"):
                        now = tuple(con.execute("SELECT COUNT(*), IFNULL(MAX(id), 0), TOTAL(mtime) FROM photos").fetchone())
                        if now != seen:
                            seen = now
                            if look_todo(con, db_path)[0]:
                                look_start()
                finally:
                    con.close()
            except Exception as e:
                print(f"Couldn't check for photos to look at: {e}", flush=True)
    before = app.start_auto_scan

    def start_all():
        before()
        threading.Thread(target=look_watch, daemon=True).start()
    app.start_auto_scan = start_all

    @app.post("/api/look/start")
    def api_look_start():
        d = db()
        d.execute("INSERT OR REPLACE INTO meta VALUES('look', 'on')")
        d.commit()
        look_start()
        return jsonify(ok=True)

    @app.post("/api/look/stop")
    def api_look_stop():
        LOOK["stop"] = True
        return jsonify(ok=True)

    @app.route("/api/look/status")
    def api_look_status():
        return jsonify({k: v for k, v in LOOK.items() if k != "stop"})

    def have_model():
        return all((look_dir(models_dir) / Path(FILES[f]).name).exists() for f in ("text", "tokenizer"))

    def look_box(d):
        """Turn it on, how far it got, or that it's ready."""
        if LOOK["state"] == "running":
            pct = 100 * LOOK["done"] / LOOK["total"] if LOOK["total"] else 0
            return (f'<div class="lookbox" data-look="running"><div class="lookt">{escape(LOOK["text"])}</div>'
                    f'<div class="lookbar"><i style="width:{pct:.1f}%"></i></div>'
                    '<button onclick="lookStop(this)">Stop</button> <span class="muted">You can keep using Whoto.</span></div>')
        todo = len(look_todo(d, db_path)[0])
        err = f'<p class="lookerr">{escape(LOOK["text"])}</p>' if LOOK["state"] == "error" else ""
        if look_on(d) and not todo:
            return f'{err}<div class="lookbox"><b>Ready.</b> <span class="muted">New photos are added after each scan.</span></div>'
        have = have_model()
        mb = DOWNLOAD_MB["cpu" if pick_providers("auto")[0] == "CPUExecutionProvider" else "gpu"]
        return (f'{err}<div class="lookbox"><button class="pri" onclick="lookStart(this)">{ic("eye", 16)}'
                f'{"Carry on" if look_on(d) and have else "Turn on"}</button> '
                f'<span class="muted">{f"{todo:,} photos to look at." if have else f"Downloads the model once (about {mb} MB), then looks at {todo:,} photos."}'
                '</span></div>')
    S.look_box = look_box

    # ---- the page
    def words(d):
        """How the places in the library may be written, in other languages too."""
        def make():
            full = [r[0] for r in d.execute("SELECT DISTINCT place FROM photo_gps WHERE place IS NOT NULL AND lat IS NOT NULL")]
            return place_words(full, other_place_names({p.removeprefix("Near ") for f in full for p in f.split(", ")}, S.places_dir))
        key = tuple(d.execute("SELECT COUNT(place), IFNULL(MAX(photo_id), 0) FROM photo_gps").fetchone())
        if WORDS.get("key") != key:
            WORDS.update(key=key, v=make())
        return WORDS["v"]
    WORDS = {}

    def understand(d, text):
        named = [(r[0], r[1]) for r in d.execute("SELECT id, name FROM persons WHERE name IS NOT NULL")]
        return parse(text, named, words(d), MONTHS)

    def matching(d, q):
        """Photo ids for the names, places and dates of a search, newest first. (What a photo shows comes after.)"""
        po = photo_order(d)
        ids = po["ids"]
        ok = np.ones(len(ids), bool)
        if q.people:
            photo, person = face_data(d)["photo"], state(d)[0]
            for p in q.people:
                ok &= np.isin(ids, photo[person == p])
            if q.only:
                ok &= ~np.isin(ids, photo[~np.isin(person, q.people)])
        if q.start or q.end or q.months:
            ok &= np.array([in_dates(po["taken"].get(i), q) for i in ids.tolist()], bool)
        if q.places:
            sets = [set() for _ in q.places]
            for pid, place in d.execute("SELECT photo_id, place FROM photo_gps WHERE place IS NOT NULL AND lat IS NOT NULL"):
                parts = place.removeprefix("Near ").split(", ")
                for s, want in zip(sets, q.places):
                    if want in parts:
                        s.add(pid)
            both = set.intersection(*sets) or set.union(*sets)  # "Beijing, China" is one place; "Beijing and Paris" are two
            ok &= np.isin(ids, np.fromiter(both, np.int64, len(both)))
        sel = np.nonzero(ok)[0]
        return ids[sel[np.argsort(po["rank"][sel], kind="stable")]].tolist()

    def date_label(q):
        a, b = q.start, q.end
        if a and b and a != b:
            return f"{a}–{b}"
        if a and b:
            if len(a) == 7:
                return f"{calendar.month_name[int(a[5:])]} {a[:4]}"
            return nice_date(a + " 00:00:00").split(",")[0] if len(a) == 10 else a
        return f"{a} or later" if a else f"{b} or earlier"

    def without(q, out):
        """The search without some of its parts (their places in q.found; "x": no one else)."""
        q = copy.copy(q)
        q.found, gone = [f for i, f in enumerate(q.found) if i not in out], [f for i, f in enumerate(q.found) if i in out]
        for kind, label, v in gone:
            if kind == "person":
                q.people = [p for p in q.people if p != v]
            elif kind == "date":
                q.start = q.end = None
            elif kind == "month":
                q.months = set()  # one part, even when it's a season
            elif kind == "place":
                q.places = [p for p in q.places if p != label]
            else:
                q.text = ""
        if "x" in out or not q.people:
            q.only = False
        return q

    def instead(d, q, out, base):
        """Nothing fits all of it: what does without one part, most photos first."""
        parts = [(i, f) for i, f in enumerate(q.found) if i not in out and f[0] != "text"]
        tries = []
        if len(parts) > 1:
            for i, (kind, label, v) in parts:
                n = len(matching(d, without(q, out | {i})))
                word = date_label(q) if kind == "date" else calendar.month_name[v] if kind == "month" else label
                tries.append((n, i, word, kind in ("date", "month")))
        if q.only and "x" not in out:
            tries.append((len(matching(d, without(q, out | {"x"}))), "x", "No one else", True))
        tries = sorted((t for t in tries if t[0]), key=lambda t: -t[0])[:4]
        if not tries:
            return ""
        drop = lambda i: ",".join(map(str, sorted(out | {i}, key=str)))
        return ('<p>Try it without one part:</p><div class="tryit">' + "".join(
            f'<a class="btn" href="{base}&drop={drop(i)}"><span>Without</span> <b class="{"" if plain else "notr"}">{escape(word)}</b> '
            f'<span class="muted">{n:,} photo{"s" if n != 1 else ""}</span></a>' for n, i, word, plain in tries) + "</div>")

    @app.route("/search")
    def search_page():
        d = db()
        text = " ".join((request.args.get("q") or "").split())[:300]
        whole = understand(d, text)
        out = {int(x) if x.isdigit() else x for x in (request.args.get("drop") or "").split(",") if x.isdigit() or x == "x"}
        out &= {*range(len(whole.found)), "x"}
        q = without(whole, out)
        base0 = "/search?q=" + quote(text)
        ready = look_on(d) and have_model() and LOOK["state"] != "error"
        chips, covers = [], pick_covers(d, q.people)
        can_drop = len(q.found) + bool(q.only) > 1
        cross = lambda i: (f'<a class="x" title="Search without this" href="{base0}&drop={",".join(map(str, sorted(out | {i}, key=str)))}">×</a>' if can_drop else "")
        for i, (kind, label, v) in enumerate(whole.found):
            if i in out:
                continue
            if kind == "person":
                chips.append('<span class="chip">' + (f'<img src="/face/{covers[v]}.jpg" alt="">' if covers.get(v) else "")
                             + f'<a href="/p/{v}" class="notr">{escape(label)}</a>{cross(i)}</span>')
            elif kind == "date":
                chips.append(f'<span class="chip plain">{ic("calendar", 16)}<span>{date_label(q)}</span>{cross(i)}</span>')
            elif kind == "month":
                chips.append(f'<span class="chip plain">{ic("calendar", 16)}<span>{calendar.month_name[v]}, any year</span>{cross(i)}</span>')
            elif kind == "place":
                chips.append(f'<span class="chip plain">{ic("map", 16)}<span class="notr">{escape(label)}</span>{cross(i)}</span>')
            else:
                chips.append(f'<span class="chip plain{"" if ready else " off"}">{ic("eye", 16)}<span class="notr">{escape(label)}</span>{cross(i)}</span>')
        if q.only:
            chips.append(f'<span class="chip plain"><span>No one else</span>{cross("x")}</span>')
        head = ('<h1>Search</h1><form class="sform" action="/search"><input type="text" name="q" autocomplete="off" spellcheck="false" '
                f'value="{escape(text)}" placeholder="Names, a place, a date, or what the photo shows…"{"" if text else " autofocus"}>'
                f'<button class="pri">{ic("search", 16)}Search</button></form>')
        if not text:
            return page("Search", head + '<p class="muted">Write it as you would say it: who is in the photo (the names you gave), where, and when. '
                        'For example “Anna and Ben in Paris in 2019”. All of it has to fit.</p>'
                        '<h2>What’s in the photo</h2><p class="muted">Whoto can also find what a photo shows, like “beach at sunset” or “birthday cake”. '
                        'It all happens on this computer.</p>' + look_box(d), "search")
        head += f'<div class="found">{"".join(chips)}</div>'
        hits = matching(d, q) if q else []
        nothing = lambda: '<div class="nofit"><p class="muted">No photos fit all of this.</p>' + instead(d, whole, out, base0) + "</div>"
        note = ""
        if q.places:
            n = memo("nlocated", lambda: d.execute("SELECT COUNT(*) FROM photo_gps WHERE lat IS NOT NULL").fetchone()[0])
            note += f'<p class="muted">Only photos with a location can be found by place: {n:,} of {len(photo_order(d)["ids"]):,}.</p>'
        base = base0 + (f"&drop={','.join(map(str, sorted(out, key=str)))}" if out else "")
        pg, per = pg_arg(), per_arg("photos")
        if q.text and ready:
            others = len(q.found) > 1
            try:
                best = memo(("look", text, tuple(sorted(map(str, out))), LOOK["done"]), lambda: look_for(d, db_path, models_dir, q.text, hits if others else None))
            except LookError as e:
                return page("Search", head + f'<p class="lookerr">{escape(str(e))}</p>', "search")
            if LOOK["state"] == "running":
                note += look_box(d)
            taken = photo_order(d)["taken"]
            cells = "".join(f'<a href="/photo/{i}" data-view="{i}" title="{escape(taken.get(i) or "No date")}">'
                            f'<img loading="lazy" src="/thumb/{i}.jpg"></a>' for i, _ in best[(pg - 1) * per: pg * per])
            if not best:
                return page("Search", head + note + nothing(), "search")
            return page("Search", head + note + '<p class="muted">The photos that fit best come first. Further down they fit less and less.</p>'
                        f'<div class="photos">{cells}</div>' + pager(pg, len(best), per, base, "photos"), "search")
        if q.text:
            note += ('<div class="lookoff"><p>This part isn’t a name, place or date in your library: '
                     f'<b class="notr">{escape(q.text)}</b></p><p class="muted">To find it by what the photos show, turn that on:</p>{look_box(d)}</div>')
            if len(q.found) == 1:  # nothing else to look for
                return page("Search", head + note, "search")
        taken = photo_order(d)["taken"]
        phs, old = by_time([{"id": i, "taken": taken.get(i)} for i in hits])
        n = len(phs)
        return page("Search", head + note + (f'<p class="muted">{n:,} photo{"s" if n != 1 else ""}</p>' + photo_grid(phs, pg, per, base, old) if n else
                                             nothing()), "search")
