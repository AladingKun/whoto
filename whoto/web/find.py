"""Search: photos by a sentence with names, places and dates (search.py), and by what they show (look.py)."""

import re
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import numpy as np

from ..db import connect_db, face_data
from ..look import forget_looks, DOWNLOAD_MB, FILES, look_at_photos, look_dir, look_for, look_todo, LookError
from ..models import pick_providers
from ..places import nice_date, other_place_names
from ..search import in_dates, month_names, parse, place_words, Query, season, SEASONS
from .icons import ic
from .langs import LANGS


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify, redirect, request
    from markupsafe import escape
    import calendar
    import threading
    db, db_path, JOB, memo, models_dir, page, photo_order, state = S.db, S.db_path, S.JOB, S.memo, S.models_dir, S.page, S.photo_order, S.state
    MONTHS = month_names(LANGS.values())

    # ---- looking at the photos, in the background
    LOOK = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False}
    S.LOOK = LOOK
    look_lock = threading.Lock()

    def look_on(d):
        return (d.execute("SELECT v FROM meta WHERE k='look'").fetchone() or [""])[0] == "on"

    S.look_on = look_on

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

    @app.post("/api/look/again")
    def api_look_again():
        """Every photo from the start: when the search finds strange things, or its file is damaged."""
        if LOOK["state"] == "running":
            return jsonify(error="Whoto is already looking at your photos.")
        if not look_on(db()):
            return jsonify(error="Turn it on first.")
        try:
            forget_looks(db_path)
        except Exception:  # a damaged file: a new one
            try:
                Path(db_path).with_name(Path(db_path).stem + ".look.db").unlink(missing_ok=True)
            except OSError as e:
                return jsonify(error=f"Couldn't start again: {e}")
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
        todo = memo(("look_todo", LOOK["done"], LOOK["state"]), lambda: len(look_todo(d, db_path)[0]))
        err = f'<p class="lookerr">{escape(LOOK["text"])}</p>' if LOOK["state"] == "error" else ""
        if look_on(d) and not todo:
            return f'{err}<div class="lookbox"><b>Ready.</b> <span class="muted">New photos are added after each scan.</span> <button class="sm" onclick="lookAgain()">Look at all photos again…</button></div>'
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
        return parse(text, named, words(d), MONTHS, south=south(d)) if text else Query()

    def south(d):
        """Are most photos from south of the equator? (Summer starts in December there.)"""
        return memo("south", lambda: bool(d.execute("SELECT IFNULL(AVG(lat < 0), 0) > 0.5 FROM photo_gps WHERE lat IS NOT NULL").fetchone()[0]))

    def day(x):
        """Is it a year, a month or a day, as "2019-07"?"""
        m = re.fullmatch(r"(1[89]\d\d|20\d\d)(?:-(\d\d)(?:-(\d\d))?)?", x)
        return bool(m and 1 <= int(m[2] or 1) <= 12 and 1 <= int(m[3] or 1) <= 31)

    def read_when(raw, d):
        """A date as it's written in the address: "2019", "2019-07", "2019-07-04", "2010..2015", "..2015", "m7" (July of any year),
        "summer", "summer-2019", or two of them ("summer,2010..2015"). (months, start, end, [(kind, label, value)]), or None."""
        a, dots, b = raw.partition("..")
        name, _, year = raw.partition("-")
        if "," in raw:
            two = [read_when(x, d) for x in raw.split(",", 1)]
            return (two[0][0] | two[1][0], two[0][1] or two[1][1], two[0][2] or two[1][2], two[0][3] + two[1][3]) if all(two) else None
        if name in SEASONS and (not year or (day(year) and len(year) == 4)):
            return (*season(name, year or None, south(d)), [("season", name, (name, int(year) if year else None))])
        if re.fullmatch(r"m([1-9]|1[0-2])", raw):
            return {int(raw[1:])}, None, None, [("month", "", int(raw[1:]))]
        if (dots and (a or b) and all(day(x) for x in (a, b) if x)) or day(raw):
            return set(), a or None, (b if dots else a) or None, [("date", raw, a or b)]

    def add_filters(d, q, args):
        """Put the people, places and date of the address into q. Returns [(name in the address, value, what it says)]."""
        out = []
        for raw in dict.fromkeys(args.getlist("who")[:5]):
            r = d.execute("SELECT id, name FROM persons WHERE id=?", (raw,)).fetchone() if raw.isdigit() else None
            if r and r["id"] not in q.people:
                q.people.append(r["id"])
                out.append(("who", raw, f'<span class="notr">{escape(r["name"])}</span>' if r["name"] else "<span>Unnamed group</span>"))
        if args.get("alone") and q.people:
            q.only = True
            out.append(("alone", "1", "<span>No one else</span>"))
        for raw in args.getlist("at")[:3]:
            if raw in set(words(d).values()) and raw not in q.places:
                q.places.append(raw)
                out.append(("at", raw, f'<span class="notr">{escape(raw)}</span>'))
        raw = args.get("when") or ""
        when = read_when(raw, d)
        if when:
            q.months, q.start, q.end, found = when
            q.found += found
            out.append(("when", raw, ", ".join(f"<span>{part_label(q, *f)}</span>" for f in found)))
        return out

    def as_address(q):
        """What a sentence asks for, as the filter's address: [(name, value)]."""
        out = [("who", i) for i in q.people] + [("at", p) for p in q.places] + ([("alone", "1")] if q.only else [])
        season_ = next((f[2] for f in q.found if f[0] == "season"), None)
        when = [f"{season_[0]}-{season_[1]}" if season_[1] else season_[0]] if season_ else [f"m{min(q.months)}"] if q.months else []
        if (q.start or q.end) and not (season_ and season_[1]):
            when.append(q.start if q.start == q.end else f"{q.start or ''}..{q.end or ''}")
        return out + ([("when", ",".join(when))] if when else []) + ([("show", q.text)] if q.text else [])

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
            if len(a) == 7 and [f for f in q.found if f[0] == "season"]:
                return f"{a[:4]}" if a[:4] == b[:4] else f"{a[:4]}/{b[2:4]}"
            return f"{a}–{b}"
        if a and b:
            if len(a) == 7:
                return f"{calendar.month_name[int(a[5:])]} {a[:4]}"
            return nice_date(a + " 00:00:00").split(",")[0] if len(a) == 10 else a
        day_ = lambda x: nice_date(x + " 00:00:00").split(",")[0] if len(x) == 10 else x
        return f"{day_(a)} or later" if a else f"{day_(b)} or earlier"

    def part_label(q, kind, label, v):
        """A date, month or season, in words."""
        if kind == "date" and q.start and q.end and q.start != q.end and len(q.start) == 10:
            return " – ".join(f"<span>{escape(nice_date(x + ' 00:00:00').split(',')[0])}</span>" for x in (q.start, q.end))
        if kind == "date":
            return f"<span>{escape(date_label(q))}</span>"
        if kind == "month":
            return f"<span>{calendar.month_name[v]}, any year</span>"
        name = label.capitalize()
        return f'<span>{name}</span> <span class="notr">{date_label(q)}</span>' if v[1] else f"<span>{name}, any year</span>"

    @app.route("/api/search/places")
    def api_search_places():
        """[[place, photos, [how it may be written]]], most photos first."""
        def make():
            d = db()
            n, names = {}, {}
            for (place, c) in d.execute("SELECT place, COUNT(*) FROM photo_gps WHERE place IS NOT NULL AND lat IS NOT NULL GROUP BY place"):
                for p in set(place.removeprefix("Near ").split(", ")):
                    n[p] = n.get(p, 0) + c
            for w, p in words(d).items():
                names.setdefault(p, []).append(w)
            return [[p, c, names.get(p, [p.lower()])] for p, c in sorted(n.items(), key=lambda x: (-x[1], x[0]))]
        return jsonify(memo("placenames", make))

    def by_text(f, ids):
        """What a photo shows. ids: the photos that fit the rest of the filter, newest first. Returns (photos, a note, are they
        best first?). Captions you wrote come before what Whoto sees in the photos."""
        d, others = f.d, bool(f.of or f.album) or len(f.parts) > 1
        like = "%" + re.sub(r"([%_!])", r"!\1", f.text) + "%"
        said = {r[0] for r in d.execute("SELECT photo_id FROM photo_edits WHERE caption LIKE ? ESCAPE '!'", (like,))}
        caps, err = [i for i in ids if i in said], ""
        if look_on(d) and have_model() and LOOK["state"] != "error":
            try:
                best = memo(("look", f.url(view="grid"), LOOK["done"]), lambda: look_for(d, db_path, models_dir, f.text, ids if others else None))
                own, can = set(caps), set(ids)
                return caps + [i for i, _ in best if i not in own and i in can], look_box(d) if LOOK["state"] == "running" else "", True
            except LookError as e:
                err = f'<p class="lookerr">{escape(str(e))}</p>'
        note = err or ('<div class="lookoff"><p>This part isn’t a name, place or date in your library: '
                       f'<b class="notr">{escape(f.text)}</b></p><p class="muted">To find it by what the photos show, turn that on:</p>{look_box(d)}</div>')
        if caps:  # the caption says it
            return caps, note + '<p class="muted">Found in captions:</p>', False
        return ids if others else [], note, False

    S.add_filters, S.matching, S.by_text = add_filters, matching, by_text

    @app.route("/search")
    def search_page():
        """A sentence: opens Photos with what it asks for. Without one: what can be asked."""
        d = db()
        text = " ".join((request.args.get("q") or "").split())[:300]
        a = as_address(understand(d, text))
        if a:
            return redirect("/photos?" + urlencode(a, quote_via=quote, safe=","))
        return page("Search", '<h1>Search</h1><form class="sform" action="/search"><input type="text" name="q" autocomplete="off" spellcheck="false" '
                    'placeholder="Names, a place, a date, or what the photo shows…" autofocus>'
                    f'<button class="pri">{ic("search", 16)}Search</button></form>'
                    '<p class="muted">Write it as you would say it: who is in the photo (the names you gave), where, and when. '
                    'For example “Anna and Ben in Paris in 2019”. All of it has to fit.</p>'
                    '<h2>What’s in the photo</h2><p class="muted">Whoto can also find what a photo shows, like “beach at sunset” or “birthday cake”. '
                    'It all happens on this computer.</p>' + look_box(d), "photos")
