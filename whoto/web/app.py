"""The web pages (python -m whoto serve): every page and action of Whoto in the browser."""

import base64
import hashlib
import io
import json
import math
import os
import random
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import cv2
import numpy as np

from ..backups import (
    backup_conf, BACKUP_EVERY, backup_if_old, BACKUP_KEEPS, BACKUP_WHY, list_backups, make_backup,
    pending_restore_file, put_back_pending,
)
from ..common import APP_DIR, SIDE_TURN
from ..copies import best_copy, copy_sets, find_copies
from ..db import (
    _face_key, bump_faces_version, connect_db, face_data, face_data_dropped, face_state, FACES_COLS, FACES_COLS_ALL,
    get_settings, open_db, person_by_name,
)
from ..export import export_people, export_rows, inside_roots
from ..family import (
    all_relations, FAMILY_BASES, REL_GEN, rel_problems, rel_role, relations_of, ROLE_LABEL, role_name, ROLE_ORDER,
    ROLES,
)
from ..grouping import (
    _Groups, find_suggestions, maybe_faces, merge_strays, person_fit, recluster, side_faces, UNSURE_MARGIN,
)
from ..images import open_rgb
from ..models import FINDERS, get_finder
from ..paths import (
    can_pick_folder, local_path, pick_folder, reveal_in_folder, save_roots, scan_roots, shown_path, wsl_form,
)
from ..places import ensure_map_files, gazetteer, MAP_LIB, map_offline, nice_date, photo_exif, read_locations
from ..scan import add_face_by_hand, find_more_faces, scan_folders
from .icons import ic
from .zh import I18N_ZH


# The pages' look and code, and the Chinese page script, kept as plain files next to this one
_STATIC = Path(__file__).resolve().parent / "static"
I18N_JS, CSS, JS = ((_STATIC / f).read_text(encoding="utf-8") for f in ("i18n.js", "whoto.css", "whoto.js"))


def create_app(db_path, models_dir=None):
    from flask import Flask, Response, abort, g, jsonify, redirect, request, send_file
    from markupsafe import escape

    models_dir = models_dir or str(APP_DIR / "models")
    app = Flask(__name__)

    # Only this computer's own Whoto pages may talk to Whoto. Whoto listens on 127.0.0.1, but every web page
    # open in the same browser can still send requests there:
    #  - Host: a site that points its own name at 127.0.0.1 ("DNS rebinding") could read your photos and
    #    names as if they were its own. Its name is in the Host header: only 127.0.0.1 / localhost pass.
    #  - Origin: another site's page could send changes (delete faces, export, take out a folder) without
    #    ever seeing the answer. Browsers say which page sent a POST: only Whoto's own pages pass.
    from urllib.parse import urlsplit
    LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

    def _where(netloc):  # "127.0.0.1:8765" -> ("127.0.0.1", 8765)
        try:
            u = urlsplit("//" + (netloc or ""))
            return (u.hostname or "").lower(), u.port or 80
        except ValueError:
            return "", 0

    @app.before_request
    def only_this_computer():
        host, port = _where(request.host)
        if host not in LOCAL_HOSTS:
            abort(403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin")
            if origin is not None:  # browsers send it with every POST (tools like curl leave it out)
                ohost, oport = _where(urlsplit(origin).netloc) if origin.startswith("http") else ("", 0)
                if ohost not in LOCAL_HOSTS or oport != port:
                    abort(403)
            elif request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                abort(403)

    cache = APP_DIR / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    with closing(open_db(db_path)) as d0:
        lib_tag = d0.execute("SELECT v FROM meta WHERE k='library_id'").fetchone()[0]
    for old in cache.glob("*_*.jpg"):  # older versions named thumbnails by photo number: remove those
        if old.stem.replace("_", "").isdigit():
            old.unlink(missing_ok=True)

    import queue
    import threading
    pool = queue.SimpleQueue()  # connections are reused: opening one each time costs ~10 ms per image

    def db():
        if "db" not in g:
            try:
                g.db = pool.get_nowait()
            except queue.Empty:
                g.db = connect_db(db_path)
        return g.db

    @app.teardown_appcontext
    def _close(_):
        d = g.pop("db", None)
        if d:
            try:
                if d.in_transaction:  # an action failed halfway: don't keep its changes (or its lock)
                    d.rollback()
                pool.put(d)
            except sqlite3.Error:
                d.close()

    # Results that take a while to work out are kept until the library changes. data_version
    # changes whenever any other connection commits (this app's own actions, a scan, a re-group).
    watch, wlock, memos = connect_db(db_path), threading.Lock(), {}

    def memo(key, make):
        with wlock:
            ver = watch.execute("PRAGMA data_version").fetchone()[0]
        hit = memos.get(key)
        if hit and hit[0] == ver:
            return hit[1]
        val = make()
        if len(memos) > 300:
            memos.clear()
        memos[key] = (ver, val)
        return val

    def state(d):
        """face_state of every face (person, confirmed, not_person, auto), aligned with face_data."""
        return memo("state", lambda: face_state(d, face_data(d)["ids"], with_auto=True))

    pmeta = {}

    def photo_order(d):
        """Every photo id (sorted) and its place when sorted newest first (undated last).
        Counting or sorting photos in the database is slow, and photos only change in a scan."""
        key = (d.execute("SELECT IFNULL(MAX(id), 0) FROM photos").fetchone()[0],
               (d.execute("SELECT v FROM meta WHERE k='photos_version'").fetchone() or [0])[0])
        if pmeta.get("v", {}).get("key") != key:
            cur = d.cursor()
            cur.row_factory = None
            rows = cur.execute("SELECT id, taken, error IS NULL FROM photos ORDER BY id").fetchall()
            ids = np.array([r[0] for r in rows], np.int64)
            o = sorted(range(len(rows)), key=lambda i: (rows[i][1] is None, rows[i][1] or "", rows[i][0]))
            undated = sum(1 for r in rows if r[1] is None)
            dated = o[:len(o) - undated][::-1] + o[len(o) - undated:][::-1]  # newest first, then undated (newest id first)
            rank = np.empty(len(ids), np.int64)
            rank[np.array(dated, np.int64)] = np.arange(len(ids))
            pmeta["v"] = dict(key=key, ids=ids, rank=rank, taken={r[0]: r[1] for r in rows},
                              bytime=sorted((r[1], r[0]) for r in rows if r[1] is not None),  # for the Calendar
                              good=np.array([r[0] for r in rows if r[2]], np.int64))  # photos that could be read
        return pmeta["v"]

    def page(title, body, nav=""):
        d = db()
        nphotos = len(photo_order(d)["ids"])
        nfaces = memo("nfaces", lambda: d.execute("SELECT COUNT(*) FROM faces").fetchone()[0])
        tabs = [("people", "/", "People", "people"), ("photos", "/photos", "Photos", "image"), ("together", "/together", "Photos together", "venn"),
                ("calendar", "/calendar", "Calendar", "calendar"),
                ("places", "/places", "Places", "map"), ("peoplemap", "/peoplemap", "Family", "network"), ("todo", "/todo", "To do", "todo"),
                ("settings", "/settings", "Settings", "sliders")]
        nav = {"hidden": "people", "folders": "settings"}.get(nav, nav)  # where they live now
        if nav in ("suggest", "unsorted", "strangers", "copies"):  # the To do jobs: show where you came from
            nav = "todo"
            body = '<a class="crumb" href="/todo">← To do</a>' + body
        navh = "".join(f'<a href="{u}" class="{"on" if nav == k else ""}">{ic(i, 20)}<span>{t}</span></a>' for k, u, t, i in tabs)
        people_js = memo("people_js", lambda: json.dumps(memo("named", lambda: named_people(d)), ensure_ascii=False).replace("</", "<\\/"))
        last = d.execute("SELECT label FROM undo ORDER BY id DESC LIMIT 1").fetchone()
        undo_btn = (f'<button id="undo" class="undo" onclick="undo()" title="Undo: {escape(last["label"])} (Ctrl+Z)">'
                    f'{ic("undo", 16)}<span>Undo</span><span class="ulbl">{escape(last["label"])}</span></button>' if last else
                    f'<button id="undo" class="undo" onclick="undo()" hidden>{ic("undo", 16)}<span>Undo</span><span class="ulbl"></span></button>')
        zh, th = lang() == "zh", theme()
        return (f'<!doctype html><html lang="{"zh-CN" if zh else "en"}"' + (f' data-theme="{th}"' if th != "auto" else "") + '><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                + (f'<script src="/i18n/zh.js?v={I18N_V}"></script>' if zh else "")
                + f'<title>{escape(title)} · Whoto</title><style>{CSS_T[th]}</style><script>{JS}</script>'
                + ('<script>MAPOFF=1</script>' if memo("mapoff", lambda: map_offline(d)) else "")
                + '</head><body>'
                f'<aside class="side"><a class="logo" href="/"><span class="lg"></span>Whoto</a><nav>{navh}</nav>'
                f'<div class="sfoot">{nphotos:,} photos<br>{nfaces:,} faces<br><span>Everything stays on this computer</span></div></aside>'
                f'<div class="app"><header>'
                f'<input id="find" type="search" placeholder="Find a person, date or place…" title="A name, a year (2015), a month (March 2015, 2015-03, 2015年3月), a day, or a place" autocomplete="off" spellcheck="false"><kbd class="fk">/</kbd>'
                f'<div class="sp"></div>{undo_btn}'
                f'</header>'
                f'<main>{body}</main></div><div id="toast" class="toast"></div>'
                f'<script>PEOPLE=Promise.resolve({people_js})</script>'
                f'</body></html>')

    PER_CHOICES = {"groups": (60, 120, 300, 600), "people": (120, 240, 600, 1200), "photos": (100, 200, 500, 1000),
                   "faces": (100, 300, 600, 1000, 2000)}
    PER_DEFAULT = {"groups": 120, "people": 240, "photos": 200, "faces": 300}

    def per_arg(kind):
        """How many to show per page: picked in the 'Show N per page' menu, kept in a cookie. Photos and People load as you
        scroll, so they always fetch the same amount at a time."""
        if kind in ("photos", "people"):
            return PER_DEFAULT[kind]
        try:
            n = int(request.cookies.get("per_" + kind, ""))
        except ValueError:
            n = 0
        return n if n in PER_CHOICES[kind] else PER_DEFAULT[kind]

    def per_select(kind, per, total=None):
        if total is not None and total <= PER_CHOICES[kind][0]:
            return ""
        opts = "".join(f'<option value="{n}"{" selected" if n == per else ""}>{n:,}</option>' for n in PER_CHOICES[kind])
        return (f'<label class="persel muted">Show <select onchange="setPer(\'{kind}\',this.value)" '
                f'title="How many to show on each page">{opts}</select> per page</label>')

    def pager(pg, total, per, base, kind=None):
        pages = max(1, (total + per - 1) // per)
        ps = per_select(kind, per, total) if kind and kind not in ("photos", "people") else ""  # those load as you scroll
        if pages == 1:
            return f'<div class="pager">{ps}</div>' if ps else ""
        sep = "&" if "?" in base else "?"
        prev = f'<a class="btn" data-pg="prev" href="{base}{sep}page={pg - 1}">← Prev</a>' if pg > 1 else ""
        nxt = f'<a class="btn" data-pg="next" href="{base}{sep}page={pg + 1}">Next →</a>' if pg < pages else ""
        # photos and people load more as you scroll (the links stay for the viewer, and if that fails)
        inf = (' data-inf="1"' if kind in ("photos", "people") else "") + (f' data-offset="{(pg - 1) * per}"' if kind == "people" else "")
        return (f'<div class="pager"{inf}>{prev}<span class="muted pgn">Page {pg} of {pages}</span>{nxt}{ps}'
                + ('<span class="infmsg muted"></span>' if inf else "") + '</div>')

    MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December"]

    def month_of(r):
        t = r["taken"] or ""
        return t[:7] if len(t) >= 7 and t[:4].isdigit() and t[5:7].isdigit() and 1 <= int(t[5:7]) <= 12 else ""

    def by_time(phs):
        """?sort=old: oldest first (photos without a date stay at the end)."""
        old = request.args.get("sort") == "old"
        if old:
            phs = [r for r in phs if month_of(r)][::-1] + [r for r in phs if not month_of(r)]  # no (or a broken) date
        return phs, old

    SHOWS = (("", "All photos"), ("people", "With people"), ("named", "With people you named"))

    def show_arg():
        s_ = request.args.get("show", "")
        return s_ if s_ in ("people", "named") else ""

    def show_sql(show, a):
        """SQL that keeps only the photos (table alias a) with people, or with people you named."""
        if show == "people":
            return f" AND {a}.nfaces > 0"
        if show == "named":
            return (f" AND EXISTS(SELECT 1 FROM faces sf JOIN persons sq ON sq.id=sf.person_id "
                    f"WHERE sf.photo_id={a}.id AND sq.name IS NOT NULL)")
        return ""

    def show_tabs(base, show, extra=""):
        return ('<div class="tabs"><span class="tlbl">Show</span>'
                + "".join(f'<a href="{base}{"?show=" + k if k else ""}" class="{"on" if k == show else ""}">{t}</a>' for k, t in SHOWS)
                + f'{extra}</div>')

    def photo_grid(phs, pg, per, base, old):
        """One page of photos with a heading for each month, a newest/oldest switch and a
        'jump to a year' menu. base: the page's URL without sort/page."""
        rows = phs[(pg - 1) * per: pg * per]
        sep = "&" if "?" in base else "?"
        months = {}
        for r in phs:
            m = month_of(r)
            months[m] = months.get(m, 0) + 1
        out, last, ys = [], None, set()
        for r in rows:
            m = month_of(r)
            if m != last:
                label = f"{MONTHS[int(m[5:7]) - 1]} {m[:4]}" if m else "No date"
                y_ = m[:4] if m else "nodate"
                if y_ not in ys:  # where "Jump to" lands (not the heading itself: it sticks to the top)
                    out.append(f'<div class="yanchor" id="y{y_}"></div>')
                ys.add(y_)
                out.append(f'<div class="month">{label} <span class="muted">· {months[m]:,} photo{"s" if months[m] != 1 else ""}</span></div>')
                last = m
            out.append(f'<a href="/photo/{r["id"]}" data-view="{r["id"]}" title="{escape(r["taken"] or "No date")}">'
                       f'<img loading="lazy" src="/thumb/{r["id"]}.jpg"></a>')
        sbase = base + (f"{sep}sort=old" if old else "")
        year = lambda r: r["taken"][:4] if month_of(r) else "No date"
        years = {}  # year -> the page its first photo is on
        for i, r in enumerate(phs):
            years.setdefault(year(r), i // per + 1)
        jump = ""
        if len(years) > 1:
            now = year(rows[0]) if rows else None
            ss = "&" if "?" in sbase else "?"
            opts = "".join(f'<option value="{sbase}{ss}page={p_}#y{y if y != "No date" else "nodate"}"{" selected" if y == now else ""}>{y}</option>'
                           for y, p_ in years.items())
            jump = (f'<select class="jump" data-pg="{pg}" onchange="jumpTo(this)" title="Jump to a year">'
                    f'<option value="" disabled>Jump to…</option>{opts}</select>')
        sw = (f'<div class="tabs sortsw"><span class="tlbl">Sort</span><a href="{base}" class="{"" if old else "on"}">Newest first</a>'
              f'<a href="{base}{sep}sort=old" class="{"on" if old else ""}">Oldest first</a>{jump}</div>')
        return sw + f'<div class="photos">{"".join(out)}</div>' + pager(pg, len(phs), per, sbase, "photos")

    def pg_arg():
        try:
            return max(1, int(request.args.get("page", 1)))
        except ValueError:
            return 1

    def people_summary(d):
        """Every person with faces: {id, name, hidden, np (photos), nd (days, from photo dates), cover (face id)}.
        Counts and cover faces come from the face cache: reading them from the database means
        reading every face row, which takes seconds on a big library."""
        fd = face_data(d)
        person, conf = state(d)[:2]
        m = np.nonzero(person >= 0)[0]
        pp = np.unique(np.stack([person[m], fd["photo"][m]], 1), axis=0)[:, 0] if len(m) else np.zeros(0, np.int64)
        nphotos = dict(zip(*[a.tolist() for a in np.unique(pp, return_counts=True)]))
        # on how many different days (photos without a date don't count)
        day, tk = {}, {}
        for pid, t in d.execute("SELECT id, substr(taken, 1, 10) FROM photos WHERE taken IS NOT NULL"):
            day[pid] = day.setdefault(("d", t), len(day))
            tk[pid] = t
        last = {}  # the day each person was last in a photo
        if len(m):
            pd = np.unique(np.stack([person[m], fd["photo"][m]], 1), axis=0)
            for pr, ph in pd.tolist():
                t = tk.get(ph)
                if t and t[:4].isdigit() and t > last.get(pr, ""):
                    last[pr] = t
            dd = np.array([day.get(int(p), -1) for p in pd[:, 1].tolist()], np.int64)
            pd = np.unique(np.stack([pd[:, 0], dd], 1)[dd >= 0], axis=0)
            ndays = dict(zip(*[a.tolist() for a in np.unique(pd[:, 0], return_counts=True)]))
        else:
            ndays = {}
        quality = fd["score"][m] * np.minimum(fd["px"][m], 160)
        side = side_faces(d, fd["ids"][m])
        o = m[np.lexsort((-quality, -conf[m], side, person[m]))]  # per person: not side-on, confirmed, clearest first
        first = np.ones(len(o), bool)
        first[1:] = person[o[1:]] != person[o[:-1]]
        cover = dict(zip(person[o[first]].tolist(), fd["ids"][o[first]].tolist()))
        cover.update(chosen_covers(d))
        return [dict(id=r["id"], name=r["name"], hidden=r["hidden"], np=nphotos[r["id"]], nd=ndays.get(r["id"], 0), cover=cover[r["id"]],
                     fav=r["fav"] or 0, last=last.get(r["id"], ""))
                for r in d.execute("SELECT id, name, hidden, fav FROM persons") if r["id"] in nphotos]

    covers = {}  # person id -> face shown next to their name (kept while it is still theirs)

    def chosen_covers(d):
        """Pictures picked with ↻, while that face is still in the group."""
        return {r[0]: r[1] for r in d.execute(
            "SELECT p.id, p.cover FROM persons p JOIN faces f ON f.id=p.cover AND f.person_id=p.id")}

    def named_people(d):
        """Named people for the name boxes' suggestions, most photos first. Built into every page
        (so typing never waits behind the page's thumbnails) and served by /api/people.
        n counts photos (a person can be in a photo twice: a mirror, a collage)."""
        # counted from the face cache: in the database this reads every named face (2 s on a big library)
        names = {r[0]: (r[1], r[2]) for r in d.execute("SELECT id, name, hidden FROM persons WHERE name IS NOT NULL")}
        fd, person = face_data(d), state(d)[0]
        m = np.isin(person, list(names))
        pp = np.unique(np.stack([person[m], fd["photo"][m]], 1), axis=0)[:, 0] if m.any() else np.zeros(0, np.int64)
        up, cnt = np.unique(pp, return_counts=True)
        rows = sorted(((p, names[p][0], names[p][1], n) for p, n in zip(up.tolist(), cnt.tolist())), key=lambda r: (-r[3], r[0]))
        have = {r[0]: r[1] for r in _in(d, "SELECT id, person_id FROM faces WHERE id IN (?)",
                                        [covers[r[0]] for r in rows if r[0] in covers])}
        for p, f in chosen_covers(d).items():
            covers[p] = f
            have[f] = p
        for r in rows:
            if have.get(covers.get(r[0])) != r[0]:  # new person, or their cover face moved: pick again
                covers[r[0]] = d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY IFNULL(turn,9)<?, pinned DESC, "
                                         "score*MIN(px,160) DESC LIMIT 1", (r[0], SIDE_TURN)).fetchone()[0]
        return [dict(id=r[0], name=r[1], hidden=r[2], n=r[3], cover=covers[r[0]]) for r in rows]

    @app.route("/api/people")
    def api_people():
        return jsonify(named_people(db()))

    @app.route("/")
    def home():
        hidden = 1 if request.args.get("hidden") else 0
        pg, per = pg_arg(), per_arg("people")
        import calendar as _cal
        people = [r for r in memo("people", lambda: people_summary(db())) if r["hidden"] == hidden]
        srt = request.args.get("sort") or request.cookies.get("people_sort", "")
        srt = srt if srt in ("most", "az", "recent") else "most"
        people.sort(key=lambda r: -r["np"])
        if srt == "az":
            people.sort(key=lambda r: (r["name"] or "").casefold())
        elif srt == "recent":
            people.sort(key=lambda r: r["last"], reverse=True)
        people.sort(key=lambda r: (r["name"] is None, not (r["name"] and r["fav"])))  # favourites, then named, then the rest
        total = len(people)
        st = request.args.get("start", "")
        start = int(st) if st.isdigit() else (pg - 1) * per
        pg = start // per + 1
        rows = people[start: start + per]
        sec = lambda r: "fav" if r["name"] and r["fav"] else "named" if r["name"] else "unnamed"
        cnt = {}
        for r in people:
            cnt[sec(r)] = cnt.get(sec(r), 0) + 1
        nnamed = cnt.get("fav", 0) + cnt.get("named", 0)
        seen = lambda t: f"{_cal.month_abbr[int(t[5:7])]} {t[:4]}" if len(t) >= 7 and t[5:7].isdigit() and 1 <= int(t[5:7]) <= 12 else ""
        out, last = [], None
        for r in rows:
            named, k = bool(r["name"]), sec(r)
            if k != last:  # a heading where favourites, named people and unnamed groups start
                out.append(f'<div class="gsec" data-sec="{k}">{ {"fav": "★ Favourites", "named": "Named", "unnamed": "Not named yet"}[k]} '
                           f'<span class="muted gn">{cnt[k]:,}</span>'
                           + ('<span class="muted gsub">click one to name it, or hide strangers</span>' if k == "unnamed" else "") + '</div>')
                last = k
            sub = f'{r["np"]:,} photos' + (f' · {seen(r["last"])}' if srt == "recent" and seen(r["last"]) else "")
            out.append(
                f'<div class="pcw" data-pid="{r["id"]}" data-sec="{k}" data-name="{escape(r["name"] or "")}">'
                f'<a class="pcard {"" if named else "unnamed"}" href="/p/{r["id"]}"><img loading="lazy" src="/face/{r["cover"]}.jpg">'
                f'<div class="n">{escape(r["name"] or "Add a name")}</div><div class="c">{sub}</div></a>'
                f'<button class="cb fav{" on" if r["fav"] else ""}" title="{"Favourite: shown first. Click to remove" if r["fav"] else "Make a favourite: shown first"}" '
                f'onclick="favToggle({r["id"]},this)"{"" if named else " hidden"}>★</button>'
                f'<button class="cb shuf" title="Change picture…" onclick="coverPick({r["id"]},this)">{ic("together", 15)}</button>'
                f'<button class="cb ren" title="{"Rename" if named else "Give a name"}" onclick="cardRename({r["id"]},this)">✎</button>'
                f'<button class="cb hid" title="{"Unhide: show in People again" if hidden else "Hide: keep out of People (strangers)"}" '
                f'onclick="cardHide({r["id"]},this,{0 if hidden else 1})">{ic("eye" if hidden else "hidden", 15)}</button></div>')
        cards = "".join(out)
        if not people and not hidden and (JOB["state"] == "running" or not scan_roots(db())):
            return page("Welcome", welcome_html(), "people")  # the first start: no folders yet, or the first scan
        if not rows:
            cards = ('<div class="ftask" style="grid-column:1/-1;max-width:560px"><h2 class="fh2">No people found yet</h2><p class="muted">Whoto didn\'t find '
                         'faces in your folders yet. Add the folder with your photos, or scan your folders again.</p>'
                         f'<a class="btn pri" href="/folders">{ic("folder", 16)}Folders</a></div>') if not hidden else '<p class="muted">No hidden people.</p>'
        head = "Hidden people" if hidden else "People"
        exp = ("" if hidden or not nnamed else
               f'<button class="hbtn" onclick="exportDlg(null,\'everyone you named\')" title="Copy everyone\'s photos into a folder per person">'
               f'{ic("export", 16)}Export…</button>')
        hq = "hidden=1&" if hidden else ""
        nhid = sum(1 for r in memo("people", lambda: people_summary(db())) if r["hidden"])
        htabs = ('<div class="tabs"><span class="tlbl">Show</span>'
                 f'<a href="/" class="{"" if hidden else "on"}">Everyone</a>'
                 f'<a href="/?hidden=1" class="{"on" if hidden else ""}" title="People you hid: strangers, people you don’t want to see">'
                 f'Hidden <span class="muted">{nhid:,}</span></a></div>')
        sortsw = ('<div class="tabs sortsw"><span class="tlbl">Sort</span>' + "".join(
            f'<a href="/?{hq}sort={k}" class="{"on" if k == srt else ""}" title="{tip}" '
            f'onclick="document.cookie=\'people_sort={k};path=/;max-age=31536000;SameSite=Lax\'">{t}</a>'
            for k, t, tip in (("most", "Most photos", "The people in the most photos first"),
                              ("az", "Name", "By name"),
                              ("recent", "Recently seen", "The people in your newest photos first")))
            + '<span class="muted gsub">★ on a person makes them a favourite: always first</span></div>')
        body = f'<div class="hrow"><h1>{head}</h1>{exp}</div>{"" if hidden else new_photos_note(db())}{htabs if nhid or hidden else ""}{sortsw if people else ""}<div class="grid">{cards}</div>{pager(pg, total, per, "/?hidden=1" if hidden else "/", "people")}'
        return page(head, body, "hidden" if hidden else "people")

    def welcome_html():
        """The first start: what Whoto does, in three steps, and the first folder to add (with the scan's progress)."""
        running = JOB["state"] == "running"
        steps = (("Choose your photo folder",
                  "For example your Pictures folder: the folders inside it are included too. "
                  "Whoto only reads your photos. It never changes, moves or uploads them."),
                 ("Whoto finds the faces",
                  "The first time, it downloads its face models once (about 280 MB). A big library can take a few hours: "
                  "you can keep using your computer, and stop and carry on later."),
                 ("Name the people",
                  "Click a group of faces and give it a name: Whoto then finds that person in your other photos. "
                  "The To do list walks you through the rest."))
        ol = "".join(f'<li class="{"on" if (i == 1 if running else i == 0) else ""}"><b>{t}</b><span>{s}</span></li>'
                     for i, (t, s) in enumerate(steps))
        return (f'<div class="welcome"><div class="wicon">{ic("scan", 34)}</div><h1>Welcome to Whoto</h1>'
                '<p class="wlead">Whoto finds the people in your photos and groups them by person, like the People album on a phone. '
                'It all happens on this computer: your photos and faces never leave it.</p>'
                f'<ol class="wsteps">{ol}</ol>'
                '<div id="scanjob" class="scanjob" style="display:none"><div class="sjtext"></div><div class="prog"><i></i></div>'
                '<button class="sjstop" onclick="stopScan()">Stop</button></div>'
                + ("" if running else addf_html())
                + '<p class="muted wmore">You can add more folders later, in Settings → Folders.</p></div>'
                '<script>scanPoll()</script>')

    def faces_grid(rows, pid=None):  # pid: the faces are this person's (right-click: use as their picture)
        out = []
        for r in rows:
            link = f'<a href="/photo/{r["photo_id"]}" data-view="{r["photo_id"]}" title="View photo (arrow keys for next)">open</a>'
            keys = r.keys()
            badge, extra = "", ""
            if "conf" in keys and r["conf"]:
                badge, extra = '<span class="tag ok" title="Confirmed by you">✓</span>', ' data-conf="1"'
            elif "tag" in keys and r["tag"]:
                cls, txt, tip = r["tag"]
                badge = f'<span class="tag {cls}" title="{tip}">{txt}</span>'
            out.append(f'<div class="face" data-id="{r["id"]}"{extra} onclick="tog(this,event)"><img loading="lazy" src="/face/{r["id"]}.jpg">{badge}{link}</div>')
        return f'<div class="faces"{f" data-pid={pid}" if pid else ""}>{"".join(out)}</div>'

    def people_photos(d):
        """{person id: photos they're in}, for the people you named (not hidden): the size of a person on the maps."""
        def make():
            fd, person = face_data(d), state(d)[0]
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")], np.int64)
            m = np.isin(person, named)
            if not m.any():
                return {}
            pp = np.unique(np.stack([fd["photo"][m], person[m]], 1), axis=0)  # each person once per photo
            return dict(zip(*[x.tolist() for x in np.unique(pp[:, 1], return_counts=True)]))
        return memo("people_photos", make)

    @app.post("/api/relations")
    def relation_add():
        """On pid's page: other is pid's role (other is pid's parent …)."""
        d, b = db(), body()
        pid, other, role = b.get("pid"), b.get("other"), b.get("role")
        if role not in ROLES:
            return jsonify(error="Pick a relation.")
        names = {r[0]: r[1] for r in d.execute("SELECT id, name FROM persons WHERE id IN (?, ?)", (pid, other))}
        if pid == other or len(names) < 2 or not all(names.values()):
            return jsonify(error="Pick someone else you named.")
        base, side = ROLES[role]
        a, b_ = (other, pid) if side == "up" else (pid, other) if side == "down" else (min(pid, other), max(pid, other))
        before = {p["key"] for p in rel_problems(d)}
        snap = snapshot(d, (pid, other), with_faces=False)
        d.execute("DELETE FROM relation_no WHERE a=? AND b=? AND base=?", (a, b_, base))
        if base in ("spouse", "exspouse"):  # married now or before: one or the other
            d.execute("DELETE FROM relations WHERE a=? AND b=? AND base=?", (a, b_, "exspouse" if base == "spouse" else "spouse"))
        d.execute("INSERT OR IGNORE INTO relations VALUES(?,?,?)", (a, b_, base))
        new = [p for p in rel_problems(d) if p["key"] not in before]  # what this one would make impossible
        if new:  # say the most direct one: other problems often only follow from it
            d.rollback()
            new.sort(key=lambda p: ("twice", "loop", "gen", "parents").index(p["kind"]))
            return jsonify(error=("无法添加：" if lang() == "zh" else "Can’t add this: ") + rel_problem_text(d, new[0], would=True))
        return done(d, snap, f"Set {names[other]} as {names[pid]}’s {ROLE_LABEL[role].lower()}")

    # names and relation words in these sentences: marked while the sentence is built, then shown in bold / colour
    # on the page (html=True), or left plain (a message box can't show them)
    _NM, _KW = ("", ""), ("", "")
    nm_ = lambda s: f"{_NM[0]}{s}{_NM[1]}"
    kw_ = lambda s: f"{_KW[0]}{s}{_KW[1]}"

    def rel_markup(text, html):
        if not html:
            return re.sub("[-]", "", text)
        return (str(escape(text)).replace(_NM[0], '<b class="rn">').replace(_NM[1], "</b>")
                .replace(_KW[0], '<b class="rk">').replace(_KW[1], "</b>"))

    def _rel_phrase(names, a, b, base):
        role = ROLE_LABEL[role_name(base, "up" if base in REL_GEN else "same")]
        if lang() == "zh":
            return f"{nm_(names.get(a, ''))}是{nm_(names.get(b, ''))}的{kw_(I18N_ZH.get(role, role))}"
        return f"{nm_(names.get(a, ''))} is {nm_(names.get(b, ''))}’s {kw_(role.lower())}"

    def rel_phrase(names, a, b, base, html=False):
        """'张三 is 李四’s parent' (a's role to b), or in Chinese '张三是李四的父母' when the pages are in Chinese."""
        return rel_markup(_rel_phrase(names, a, b, base), html)

    def rel_problem_text(d, p, names=None, would=False, html=False):
        """One rel_problems() problem, in words (would: about adding one, "would have 3 parents"; html: names and
        relation words highlighted). These hold names and lists, so the Chinese is written here rather than looked
        up in I18N_ZH like the rest of the page."""
        if names is None:
            ids = sorted({*p["people"], *(x for r in p["rels"] for x in r[:2])})
            names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", ids)}
        n = lambda i: nm_(names.get(i, ""))
        phrases = [_rel_phrase(names, a, b, base) for a, b, base, _ in p["rels"]]
        return rel_markup(_rel_problem_words(p, n, phrases, would), html)

    def _rel_problem_words(p, n, phrases, would):
        if lang() == "zh":
            if p["kind"] == "loop":
                return (f"{'、'.join(n(i) for i in p['people'])}{'会' if would else ''}互为{kw_('父母或祖父母')}，形成一个循环"
                        f"（{'；'.join(phrases)}）。没有人能是自己的{kw_('祖先')}。")
            if p["kind"] == "parents":
                k = p.get("kids", 1)
                cs, ps = p["people"][:k], p["people"][k:]
                kids = [n(c) for c in cs]
                kids = "、".join(kids[:-1]) + "和" + kids[-1] if len(kids) > 1 else kids[0]  # 张三、李四和王五
                return (f"{kids}{'会' if would else ''}有 {kw_(f'{len(ps)} 位父母')}"
                        f"（{'、'.join(n(x) for x in ps)}）。一个孩子最多有{kw_('两位父母')}。")
            if p["kind"] == "twice":
                return "，而且".join(phrases) + f"。两个人只能是{kw_('一种亲属关系')}。"
            younger, older = p["people"]
            return (f"{phrases[0]}，但根据你设置的家庭关系，{n(older)}也是{n(younger)}的{kw_('长辈')}"
                    f"（{kw_('父母或祖父母')}）。")
        be, have = ("would be", "would have") if would else ("are", "has")
        if p["kind"] == "loop":
            return (f"{', '.join(n(i) for i in p['people'])} {be} each other’s {kw_('parents or grandparents')} in a circle "
                    f"({'; '.join(phrases)}). Nobody can be their own {kw_('ancestor')}.")
        if p["kind"] == "parents":
            k = p.get("kids", 1)
            cs, ps = p["people"][:k], p["people"][k:]
            who = " and ".join(n(c) for c in cs)
            return (f"{who} {have if k == 1 else ('would have' if would else 'have')} {kw_(f'{len(ps)} parents')} "
                    f"({', '.join(n(x) for x in ps)}). A child has {kw_('two at most')}.")
        if p["kind"] == "twice":
            return " and ".join(phrases) + f". Two people can only be {kw_('one kind of family')}."
        younger, older = p["people"]
        return (f"{phrases[0]}, but {n(older)} is also {kw_('above')} {n(younger)} in the family tree "
                f"({kw_('a parent or grandparent')}, through the family you set).")

    @app.post("/api/relations/reject")
    def relation_no():
        """× on a worked-out relation: it isn't worked out again."""
        d, b = db(), body()
        k = (b.get("a"), b.get("b"), b.get("base"))
        snap = snapshot(d, k[:2], with_faces=False)
        d.execute("INSERT OR IGNORE INTO relation_no VALUES(?,?,?)", k)
        return done(d, snap, rel_label("Removed", d, *k))

    @app.post("/api/relations/delete")
    def relation_del():
        d, b = db(), body()
        k = (b.get("a"), b.get("b"), b.get("base"))
        snap = snapshot(d, k[:2], with_faces=False)
        d.execute("DELETE FROM relations WHERE a=? AND b=? AND base=?", k)
        return done(d, snap, rel_label("Removed", d, *k))

    def rel_label(verb, d, a, b, base):
        """'Removed 张三 as 李四’s parent' (a's role to b)."""
        return f"{verb} {pname(d, a)} as {pname(d, b)}’s {ROLE_LABEL[role_name(base, 'up' if base in REL_GEN else 'same')].lower()}"

    def family_map_data(d):
        """Everyone in a relation: nodes [id, name, photos, cover, family, generation], links [a, b, base, a's role, b's role, worked out]."""
        rel = {k: v for k, v in memo("relall", lambda: all_relations(d)).items() if k[2] in FAMILY_BASES}
        ids = sorted({k[0] for k in rel} | {k[1] for k in rel})
        if not ids:
            return [], []
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", ids)}
        nph = people_photos(d)
        # generations: parents a row above their children, spouses and siblings on the same row
        adj = {}
        for a, b, base in rel:
            g_ = REL_GEN.get(base, 0)
            adj.setdefault(a, []).append((b, g_))
            adj.setdefault(b, []).append((a, -g_))
        lvl, fam = {}, {}
        for k, start in enumerate(sorted(ids, key=lambda i: -nph.get(i, 0))):
            if start in lvl:
                continue
            lvl[start], q, comp = 0, [start], []
            while q:
                u = q.pop()
                comp.append(u)
                fam[u] = k
                for v, g_ in adj.get(u, []):
                    if v not in lvl:
                        lvl[v] = lvl[u] + g_
                        q.append(v)
            m = min(lvl[u] for u in comp)
            for u in comp:
                lvl[u] -= m
        famno = {f: n for n, f in enumerate(sorted(set(fam.values())))}
        covers = pick_covers(d, ids)
        nodes = [[i, names[i], nph.get(i, 0), covers.get(i), famno[fam[i]], lvl[i]] for i in ids]
        links = []
        for (a, b, base), why in rel.items():
            sa, sb = ("up", "down") if base in REL_GEN else ("same", "same")
            links.append([a, b, base, ROLE_LABEL[role_name(base, sa)], ROLE_LABEL[role_name(base, sb)], 0 if why is None else 1])
        return nodes, links

    @app.route("/peoplemap")
    def people_map():
        d = db()
        view = request.args.get("view")
        view = view if view in ("family", "problems") else "tree"
        probs = memo("relprob", lambda: rel_problems(d, memo("relall", lambda: all_relations(d))))
        vsw = ('<div class="tabs"><span class="tlbl">Show</span>'
               f'<a href="/peoplemap?view=tree" class="{"on" if view == "tree" else ""}" title="Generations in rows: parents above their children">Family tree</a>'
               f'<a href="/peoplemap?view=family" class="{"on" if view == "family" else ""}" title="Family as a web: drag people around">Relations</a>'
               + (f'<a href="/peoplemap?view=problems" class="{"on" if view == "problems" else ""}" title="Family that can’t be right: fix it here">'
                  f'Problems{f" <span class=pbad>{len(probs)}</span>" if probs else ""}</a>' if probs or view == "problems" else "") + '</div>')
        if view == "problems":
            return page("Family", f'<h1>Family</h1>{vsw}' + rel_problems_html(d, probs), "peoplemap")
        if probs:  # on the other views: say so, once, above them
            vsw += (f'<div class="note rbad"><b>{len(probs)} thing{"s" if len(probs) != 1 else ""} in the family don’t add up.</b> '
                    f'<a href="/peoplemap?view=problems">See and fix</a></div>')
        nodes, links = family_map_data(d)
        if not nodes:
            body = (f'<h1>Family</h1>{vsw}<p class="muted">No family yet. Open a person, then the <b>Family</b> tab: '
                    f'say who are their parents, children, siblings …</p>')
            return page("Family", body, "peoplemap")
        focus = request.args.get("focus", "")
        focus = int(focus) if focus.isdigit() else None
        ids = {n[0] for n in nodes}
        deg = request.args.get("deg", "2")
        deg = int(deg) if deg in ("1", "2", "3", "4") else 2
        if view == "tree" and focus is None:  # nobody picked yet: ask whose family, with the people with the most family set
            close = {}
            for a, b, base, *_ in links:
                if base in ("parent", "spouse", "exspouse", "sibling", "halfsibling", "stepsibling"):
                    close[a], close[b] = close.get(a, 0) + 1, close.get(b, 0) + 1
            top = sorted(ids, key=lambda i: (-close.get(i, 0), -next(n[2] for n in nodes if n[0] == i)))[:10]
            names = {n[0]: n[1] for n in nodes}
            cv = pick_covers(d, top)
            picks = "".join(f'<a class="chip" href="/peoplemap?view=tree&deg={deg}&focus={i}">'
                            + (f'<img src="/face/{cv[i]}.jpg" alt="">' if cv.get(i) else "") + f'{escape(names[i])}</a>' for i in top)
            body = (f'<h1>Family</h1>{vsw}<div class="ftask"><h2 class="fh2">Whose family?</h2>'
                    f'<input type="text" class="ftwho" placeholder="Type a name…" autocomplete="off" spellcheck="false">'
                    f'<p class="muted">Or pick one of the people with the most family set:</p><div class="chips ftpicks">{picks}</div></div>'
                    f'<script>ftWho({deg})</script>')
            return page("Family", body, "peoplemap")
        if view == "tree" and focus is not None:
            rl = {o: ROLE_LABEL[r] for o, r, *_ in relations_of(memo("relall", lambda: all_relations(d)), focus)}
            nodes = [n + [rl.get(n[0], "")] for n in nodes]
        data = json.dumps({"nodes": nodes, "links": links, "family": 1, "focus": focus, "deg": deg if view == "tree" else 0}, ensure_ascii=False)
        if view == "tree":
            fname = d.execute("SELECT name FROM persons WHERE id=?", (focus,)).fetchone()
            fname = fname[0] if fname else ""
            cov = pick_covers(d, [focus]).get(focus)
            steps = (f'<div class="ftlvl" id="ftlvl" data-lv="{deg}">'
                     f'<a class="ftdn{" off" if deg <= 1 else ""}" href="/peoplemap?view=tree&deg={max(1, deg - 1)}&focus={focus}" aria-label="Show less">'
                     '<svg viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg></a>'
                     '<span class="ftmid"><span class="ftname"></span><span class="ftpips">'
                     + "".join(f'<i class="ftpip{" on" if k <= deg else ""}"></i>' for k in range(1, 5))
                     + '</span><span class="ftn"></span></span>'
                     f'<a class="ftup{" off" if deg >= 4 else ""}" href="/peoplemap?view=tree&deg={min(4, deg + 1)}&focus={focus}" aria-label="Show more">'
                     '<svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg></a></div>')
            pick = (f'<div class="ftbar"><span class="tlbl">Whose family</span><a class="chip" href="/p/{focus}?tab=family">'
                    + (f'<img src="/face/{cov}.jpg" alt="">' if cov else "") + f'{escape(fname)}</a>'
                    f'<input type="text" class="ftwho" placeholder="Type another name…" autocomplete="off" spellcheck="false">{steps}</div>')
            if focus not in ids:
                body = (f'<h1>Family</h1>{vsw}{pick}<p class="muted">No family set for {escape(fname)} yet. '
                        f'<a href="/p/{focus}?tab=family">Add some on their page</a>.</p>'
                        f'<script>ftWho({deg})</script>')
                return page("Family", body, "peoplemap")
            body = (f'<h1>Family</h1>{vsw}{pick}<p class="muted">Their family in generations: parents '
                    f'above their children, couples side by side. Click someone to see all their relations, or to show their family instead. '
                    f'Drag to move, scroll to zoom.</p>'
                    f'<div class="pmapw"><svg id="pmap" class="pmap ftree"></svg><div id="pmside" class="pmside" hidden></div></div>'
                    '<div class="relkey"><span><i class="k-line"></i>parents and their children</span><span><i class="k-spouse"></i>couples</span>'
                    '<span><i class="k-ex"></i>exes</span>'
                    '<span><i class="k-half2"></i>half- · step-siblings</span></div>'
                    f'<script>familyTree({data})</script>')
        else:
            body = (f'<h1>Family</h1>{vsw}<p class="muted">Family as you set it on each person’s page, and what follows from it: '
                    f'parents above their children, spouses and siblings side by side. Click someone to see their relations. '
                    f'Drag to move, scroll to zoom.</p>'
                    f'<div class="pmapw"><svg id="pmap" class="pmap"></svg><div id="pmside" class="pmside" hidden></div></div>'
                    '<div class="relkey"><span><i class="k-parent"></i>parent · child</span><span><i class="k-grand"></i>grandparent · grandchild</span>'
                    '<span><i class="k-aunt"></i>aunt or uncle · niece or nephew</span><span><i class="k-cousin"></i>cousins</span>'
                    '<span><i class="k-spouse"></i>spouses</span><span><i class="k-ex"></i>exes</span><span><i class="k-sibling"></i>siblings</span>'
                    '<span><i class="k-half"></i>half- · step-siblings</span><span><i class="k-inlaw"></i>in-laws</span><span><i class="k-rel"></i>relatives</span></div>'
                    f'<script>peopleMap({data})</script>')
        return page("Family", body, "peoplemap")

    def rel_problems_html(d, probs):
        """Family → Problems: each thing that can't be right, in words, with the relations behind it and Remove."""
        if not probs:
            return ('<div class="ftask"><h2 class="fh2">Nothing to fix</h2><p class="muted">All the family you set adds up.</p></div>')
        ids = sorted({x for p in probs for x in (*p["people"], *(y for r in p["rels"] for y in r[:2]))})
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", ids)}
        covers = pick_covers(d, ids)
        title = {"loop": "Someone is their own ancestor", "parents": "More than two parents",
                 "twice": "Set as two kinds of family", "gen": "Family across generations"}
        cards = ""
        for p in probs:
            who = "".join(f'<a class="chip" href="/p/{i}?tab=family">'
                          + (f'<img src="/face/{covers[i]}.jpg" alt="">' if covers.get(i) else "") + f'{escape(names.get(i, ""))}</a>'
                          for i in p["people"])
            rows = "".join(
                f'<div class="frow"><span class="fname notr"><span>{rel_phrase(names, a, b, base, html=True)}</span>'
                + ("" if mine else ' <span class="rauto" title="Whoto worked this out from other relations">worked out</span>')
                + f'</span><button class="sm" onclick="{"relDel" if mine else "relNo"}({a},{b},\'{base}\')" '
                f'title="{"Remove this relation" if mine else "Remove: it won’t be worked out again"}">Remove</button></div>'
                for a, b, base, mine in p["rels"])
            cards += (f'<div class="fcard rprob"><div class="ftitle">{title[p["kind"]]}</div>'
                      f'<p class="rptext notr">{rel_problem_text(d, p, names, html=True)}</p><div class="chips">{who}</div>'
                      f'<div class="rprels">{rows}</div></div>')
        return (f'<p class="muted">Family that can’t be right. Remove the relation that’s wrong: the others follow. '
                f'Whoto doesn’t let new ones like these in; these were set before, or follow from several together. '
                f'↶ Undo takes back a removal.</p><div class="flist">{cards}</div>')

    REL_SECTIONS = (("Parents", ("parent",)), ("Spouse", ("spouse", "exspouse")), ("Siblings", ("sibling", "halfsibling", "stepsibling")),
                    ("Children", ("child",)), ("Grandparents", ("grandparent",)), ("Grandchildren", ("grandchild",)),
                    ("Aunts & uncles", ("auntuncle",)), ("Nieces & nephews", ("niecenephew",)), ("Cousins", ("cousin",)),
                    ("In-laws", ("parentinlaw", "childinlaw", "siblinginlaw")), ("Other relatives", ("relative",)))

    def relrow(d, pid):
        """The Family & friends tab: adding one at the top, then their relations in sections (parents, siblings …) as
        cards; worked-out ones are marked (the reason on hover). × removes one."""
        rel = memo("relall", lambda: all_relations(d))
        rels = relations_of(rel, pid)
        ids = list({o for o, *_ in rels} | {x for *_, why in rels if why for p_ in why for x in p_})
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", ids)} if ids else {}
        nm = lambda i: escape(names.get(i) or "")
        covers = pick_covers(d, ids)
        secs = ""
        for title, roles in REL_SECTIONS:
            items = [r for r in rels if r[1] in roles]
            if not items:
                continue
            cards = ""
            for o, role, base, a, b, why in items:
                reason = "" if why is None else " · ".join(f'{names.get(y, "")} is {names.get(x, "")}’s {ROLE_LABEL.get(rel_role(rel, x, y), "relative").lower()}'
                                                         for x, y in why)
                tags = ((f'<span class="rtag">{ROLE_LABEL[role]}</span>' if len(roles) > 1 and role != roles[0] else "")
                        + (f'<span class="rauto" title="{escape(reason)}">worked out</span>' if why else ""))
                rm = (f'relDel({a},{b},\'{base}\')' if why is None else f'relNo({a},{b},\'{base}\')')
                cards += (f'<div class="rcard{" rgot" if why else ""}"><a href="/p/{o}?tab=family" class="rcimg">'
                          + (f'<img src="/face/{covers[o]}.jpg" alt="">' if covers.get(o) else '<span class="rnoimg"></span>')
                          + f'</a><a class="rname" href="/p/{o}?tab=family">{nm(o)}</a><div class="rtags">{tags}</div>'
                          f'<button class="x rx" title="{"Remove" if why is None else "Remove: it won’t be worked out again"}" onclick="{rm}">×</button></div>')
            secs += f'<section class="rsec"><h3>{escape(title)} <span class="muted">{len(items)}</span></h3><div class="rcards">{cards}</div></section>'
        opts = "".join(f'<option value="{k}">{ROLE_LABEL[k]}</option>' for k in ROLE_ORDER)
        add = (f'<div class="reladd radd"><span class="tlbl">Add</span><select class="relrole">{opts}</select>'
               f'<input type="text" class="relwho" data-pid="{pid}" placeholder="Type a name…" autocomplete="off" spellcheck="false">'
               f'<a class="btn" href="/peoplemap?view=tree&focus={pid}">{ic("network", 16)}See in the family tree</a></div>')
        bad = [p for p in memo("relprob", lambda: rel_problems(d, rel))
               if pid in p["people"] or any(pid in r[:2] for r in p["rels"])]
        if bad:
            add += ('<div class="note rbad"><b>Doesn’t add up:</b> ' + " ".join(
                f'<span class="notr">{rel_problem_text(d, p, html=True)}</span>' for p in bad)
                + ' <a href="/peoplemap?view=problems">See and fix</a></div>')
        return ('<div class="relpage">' + add
                + (f'<div class="rsecs">{secs}</div>' if secs else '<p class="muted">None yet: pick a relation and type a name, for example their parents.</p>')
                + '<p class="muted rnote">Set a few relations and Whoto works out the rest: children of one person are siblings, a child’s '
                  'sibling is a child too, a parent’s parent a grandparent, a parent’s sibling an aunt or uncle … Worked-out ones are '
                  'marked (hover for why); × on one and it isn’t worked out again. ↶ Undo takes back a change.</p></div>'
                + '<script>relInit()</script>')

    @app.route("/p/<int:pid>")
    def person(pid):
        d = db()
        p = d.execute("SELECT * FROM persons WHERE id=?", (pid,)).fetchone()
        if not p:
            abort(404)
        tab = request.args.get("tab", "photos")
        pg = pg_arg()
        # this person's photos, newest first (kept until something changes, so paging is quick)
        def make():
            po, fd = photo_order(d), face_data(d)
            m = state(d)[0] == pid
            u = np.unique(fd["photo"][m])
            pos = np.clip(np.searchsorted(po["ids"], u), 0, max(len(po["ids"]) - 1, 0))
            u = u[np.argsort(po["rank"][pos], kind="stable")] if len(po["ids"]) else u
            return int(m.sum()), [{"id": int(x), "taken": po["taken"].get(int(x))} for x in u]
        nf, phs = memo(("photos", pid), make)
        np_ = len(phs)
        name = escape(p["name"] or "")
        hide_lbl = "Unhide" if p["hidden"] else "Hide"
        npl = d.execute("SELECT COUNT(DISTINCT f.photo_id) FROM faces f JOIN photo_gps g ON g.photo_id=f.photo_id "
                        "WHERE f.person_id=? AND g.lat IS NOT NULL", (pid,)).fetchone()[0]
        cv = next((r["cover"] for r in memo("people", lambda: people_summary(d)) if r["id"] == pid), None)
        head = ('<div class="phead">'
                + (f'<div class="pcw"><img id="pcover" src="/face/{cv}.jpg" alt="" title="Change picture…" onclick="coverPick({pid},this)" '
                   f'style="cursor:pointer"><button class="shuf" title="Change picture…" onclick="coverPick({pid},this)">✎</button></div>' if cv else "")
                + f'<div class="pnm"><div class="nmrow"><input class="title-input" id="nm" type="text" value="{name}" placeholder="Add a name" '
                f'autocomplete="off" spellcheck="false" data-pid="{pid}">'
                + (f'<button class="favb fstar{" on" if p["fav"] else ""}" onclick="favToggle({pid},this)" '
                   f'title="{"Favourite: shown first on the People page. Click to remove" if p["fav"] else "Make a favourite: shown first on the People page"}">★</button>'
                   if p["name"] else "") + '</div>'
                f'<div class="muted">{np_:,} photos · {nf:,} faces{" · not confirmed yet — give it a name to keep it" if not p["locked"] else ""}</div></div></div>'
                + f'<div class="bar"><div class="btngroup"><button data-who="{name or "this person"}" onclick="photosWith({pid},this.dataset.who)" '
                f'title="Photos where this person and someone else are both in">{ic("venn", 16)}Photos with…</button>'
                + (f'<a class="btn" href="/places?person={pid}" title="Where the {npl:,} photos of {name or "this person"} with a location were taken">'
                   f'{ic("map", 16)}Places</a>' if npl else "")
                + f'<a class="btn" href="/calendar?person={pid}" title="The days {name or "this person"} is in photos">{ic("calendar", 16)}Calendar</a></div>'
                + f'<details class="more"><summary class="btn" title="More: merge, hide, break up, delete">{ic("more", 16)}More</summary><div class="menu">'
                + (f'<button data-who="{name}" onclick="exportDlg([{pid}],this.dataset.who)"><b>Export their photos…</b>'
                   f'<span>Copy every photo of {name} into a folder (or just make a list).</span></button><hr>' if p["name"] else "")
                + f'<button onclick="pickPerson(\'Merge everyone here into…\',{{exclude:{pid}}}).then(p=>p&&api(\'/api/person/{pid}/merge\',{{name:p.name}}))">'
                f'<b>Merge into…</b><span>Same person as someone else? Move all of these faces there.</span></button>'
                f'<button onclick="api(\'/api/person/{pid}/hide\',{{hidden:{0 if p["hidden"] else 1}}},\'/\')"><b>{hide_lbl}</b>'
                f'<span>{"Show them in People again." if p["hidden"] else "Keep them out of People (for strangers). New photos of them stay hidden."}</span></button>'
                f'<hr><button class="mdanger" onclick="if(confirm(\'Break up this group? Its faces go to Unsorted faces and the name is removed. (Undo can bring it back.)\'))api(\'/api/person/{pid}/dissolve\',{{}},\'/\')">'
                f'<b>Break up group</b><span>Not one person? Its faces go back to Unsorted faces.</span></button>'
                f'<button class="mdanger" data-who="{name or "this group"}" onclick="delGroup({pid},this.dataset.who,{nf})">'
                f'<b>Delete all faces…</b><span>For strangers: removes every face here from Whoto. Asks first.</span></button>'
                f'</div></details></div>'
                f'<div class="tabs"><a href="/p/{pid}" class="{"on" if tab == "photos" else ""}">Photos</a>'
                + (f'<a href="/p/{pid}?tab=family" class="{"on" if tab == "family" else ""}" title="Parents, children, siblings …">Family</a>'
                   if p["name"] else "")
                + f'<a href="/p/{pid}?tab=faces" class="{"on" if tab == "faces" else ""}">Review faces</a>'
                + (f'<a href="/p/{pid}?tab=maybe" class="{"on" if tab == "maybe" else ""}" title="Faces that look like {name or "this person"} but aren\'t in this group (some Whoto gave to someone else): pick the ones that are them">Look-alikes</a>'
                   if p["locked"] else "") + '</div><br>')
        who = name or "this person"
        note = ""
        lr = d.execute("SELECT v FROM meta WHERE k='last_regroup'").fetchone()
        if lr and p["locked"]:
            lr = json.loads(lr[0])
            n_out, n_in = lr["out"].get(str(pid), 0), lr["in"].get(str(pid), 0)
            if n_out or n_in:
                note = (f'<p class="note">Last group update ({lr["time"]}): {n_in:,} faces joined, {n_out:,} left '
                        f'(they fit someone else better, or were added by Whoto and no longer look close enough). '
                        'Confirm faces to keep them here for good.</p>')
        head += note
        if tab == "faces":
            per = per_arg("faces")
            thr = get_settings(d)["threshold"]
            fd = face_data(d)
            person_, conf, _, auto = state(d)
            mi = np.nonzero(person_ == pid)[0]
            if p["locked"] and len(mi):
                fit = memo(("fit", pid), lambda: person_fit(fd["E"][mi], person_[mi], conf[mi], auto[mi], thr)[1])
            else:
                fit = np.ones(len(mi), np.float32)
            most = request.args.get("sort") == "most"
            cview = request.args.get("conf") == "1"  # the Confirmed tab
            insub = (conf[mi] > 0) == cview
            fsub = fit[insub]
            order = mi[insub][np.argsort(-fsub if most else fsub, kind="stable")]
            cq = "&conf=1" if cview else ""
            fbase = f"/p/{pid}?tab=faces{cq}" + ("&sort=most" if most else "")
            sortsw = ('<div class="tabs"><span class="tlbl">Show</span>'
                      f'<a href="/p/{pid}?tab=faces{cq}" class="{"" if most else "on"}" title="For cleaning up: the faces most likely to be wrong come first">Least sure first</a>'
                      f'<a href="/p/{pid}?tab=faces{cq}&sort=most" class="{"on" if most else ""}" title="For confirming quickly: the faces most likely to be right come first">Most sure first</a></div>')
            nconf_ = int((conf[mi] > 0).sum())
            sortsw = ('<div class="tabs">'
                      f'<a href="/p/{pid}?tab=faces" class="{"" if cview else "on"}" title="Faces you haven\'t confirmed yet: check them">'
                      f'Not confirmed <span class="muted">{len(mi) - nconf_:,}</span></a>'
                      f'<a href="/p/{pid}?tab=faces&conf=1" class="{"on" if cview else ""}" title="The faces you confirmed as {who}">'
                      f'Confirmed ✓ <span class="muted">{nconf_:,}</span></a></div>' + sortsw)
            fit_of = dict(zip(mi.tolist(), fit.tolist()))
            ncf = int(conf[mi].sum())
            nlow = int(((fit < thr) & (conf[mi] == 0)).sum())

            def tag(i):
                f = fit_of[i]
                if f < thr - UNSURE_MARGIN:
                    return ("low", "check", f"Doesn't look much like the others ({f:.2f}). Confirm it, or remove it if it isn't them")
                if f < thr:
                    return ("unsure", "check", f"Not sure it's them ({f:.2f}). Confirm it, or remove it if it isn't them")
                if auto[i]:
                    return None  # added by Whoto: checked again at every group update until you confirm it
                return None
            rows = [{"id": int(fd["ids"][i]), "photo_id": int(fd["photo"][i]), "conf": int(conf[i]), "tag": tag(i)}
                    for i in order[(pg - 1) * per: pg * per].tolist()]
            if p["locked"]:
                pct = ncf * 100 // max(len(mi), 1)
                intro = (sortsw + f'<div class="stats"><div class="prog" title="{pct}% confirmed"><i style="width:{pct}%"></i></div>'
                         f'<span><b>{ncf:,} of {len(mi):,}</b> faces confirmed <span class="tag ok">✓</span></span>'
                         f'<span class="muted"><span class="tag unsure">check</span> {nlow:,} might not be them</span></div>'
                         '<details class="help"><summary>How this works</summary><p>'
                         + ('Most sure first: good for confirming whole pages quickly. ' if most else
                            'Least sure first: good for finding faces that don\'t belong. ')
                         + 'Faces you haven\'t confirmed are checked again at '
                         'every group update and move if they clearly fit someone else better. Select the faces that are <b>not</b> '
                         f'{who} (shift-click selects a range), then remove or move them. <b>Confirm</b> fixes faces here for good and uses them to '
                         f'recognise {who}. Right-click a face to use it as their picture.</p></details>')
            else:
                intro = ('<p class="muted">Give this group a name (or confirm faces) to keep it. Until then it is '
                         'formed again at every group update.</p>')
            body = (intro +
                    f'<div class="bar sticky"><button onclick="selAll()">Select page</button><button data-needsel disabled onclick="selNone()">Clear</button><span id="selc" class="selc"></span><span class="selhint muted">Click faces to select them (shift-click: a range)</span>'
                    f'<button data-needsel disabled onclick="selAct(\'/api/faces/remove\',{{ids:[...sel],person:{pid}}})">Not this person</button>'
                    f'<button data-needsel disabled onclick="pickPerson(\'Move the selected faces to…\',{{exclude:{pid}}}).then(p=>p&&selAct(\'/api/faces/assign\',{{ids:[...sel],name:p.name}}))">Move to…</button>'
                    f'<button data-needsel disabled onclick="delSel()" title="Not a face, or a face that shouldn\'t be used at all: removes it from Whoto">Delete faces</button>'
                    + ("" if cview else
                       f'<button data-needsel disabled class="pri" onclick="api(\'/api/faces/confirm\',{{ids:[...sel],person:{pid}}},true)">Confirm selected</button>'
                       f'<button title="Confirm every face on this page that isn\'t selected; the next unconfirmed faces then fill the page" onclick="confirmPage({pid},{escape(json.dumps(p["name"] or "this person"))})">Confirm whole page</button>')
                    + f'{per_select("faces", per, len(order))}</div>'
                    + (faces_grid(rows, pid) if rows else
                       '<p class="muted">' + ("No confirmed faces yet: confirm faces on the Not confirmed tab." if cview else
                                              "Every face here is confirmed. They're on the Confirmed tab.") + '</p>')
                    + pager(pg, len(order), per, fbase, "faces")
                    + (f'<div class="bar" style="justify-content:center;margin-top:14px"><button class="pri" title="Confirm every face on this page '
                       f'that isn\'t selected, then show the next ones" onclick="confirmPage({pid},{escape(json.dumps(p["name"] or "this person"))})">'
                       f'Confirm whole page and show more</button></div>' if p["locked"] and len(rows) > 24 and not cview else ""))
        elif tab == "family" and p["name"]:
            body = relrow(d, pid)
        elif tab == "maybe":
            fids = maybe_faces(d, pid)
            rows = [{"id": f, "photo_id": ph} for f, ph in fids]
            if rows:
                body = (f'<p class="muted">Faces that look a bit like {who} but weren\'t close enough to add on their own, closest first. '
                        f'Select the ones that are {who}.</p>'
                        f'<div class="bar sticky"><button onclick="selAll()">Select all</button><button data-needsel disabled onclick="selNone()">Clear</button><span id="selc" class="selc"></span><span class="selhint muted">Click faces to select them (shift-click: a range)</span>'
                        f'<button data-needsel disabled class="pri" onclick="api(\'/api/faces/confirm\',{{ids:[...sel],person:{pid},add:1}})">Yes, {who}</button>'
                        f'<button data-needsel disabled onclick="api(\'/api/faces/reject\',{{ids:[...sel],person:{pid}}})">Not {who}</button></div>'
                        + faces_grid(rows))
            else:
                body = f'<p class="muted">No more faces that look like {who}. Update groups (on To do), or confirm more faces, to find others.</p>'
        else:
            sp, old = by_time(phs)
            body = photo_grid(sp, pg, per_arg("photos"), f"/p/{pid}", old)
        return page(p["name"] or "Unnamed person", head + body)

    @app.route("/suggest")
    def suggest():
        d = db()
        thr = get_settings(d)["threshold"]
        st = state(d)

        def make():
            gr = _Groups(d, st)
            return gr, find_suggestions(d, gr)
        groups, sugg = memo("suggest", make)
        per = 15

        fd = face_data(d)  # cached, so the page doesn't read thumbnails from the database
        person, conf = st[:2]
        quality = fd["score"] * np.minimum(fd["px"], 160)
        sidef = memo("side", lambda: side_faces(d, fd["ids"]))

        def faces_of(pid, k=6):
            m = np.nonzero(person == pid)[0]
            fids = fd["ids"][m[np.lexsort((-quality[m], -conf[m], sidef[m]))[:k]]]  # not side-on, confirmed, clearest first
            return "".join(f'<img loading="lazy" src="/face/{f}.jpg">' for f in fids), len(np.unique(fd["photo"][m]))

        def side(pid):
            name = d.execute("SELECT name FROM persons WHERE id=?", (pid,)).fetchone()["name"]
            imgs, nphotos = faces_of(pid)
            nm = escape(name) if name else '<span class="muted">Unnamed group</span>'
            return (f'<a class="qside" href="/p/{pid}" target="_blank" title="Open this group in a new tab">'
                    f'<div class="qfaces">{imgs}</div><div class="n">{nm}</div><div class="c">{nphotos:,} photos</div></a>'), name

        regroup = ('<div class="bar"><button onclick="regroup(\'/suggest\')" '
                   'title="Sort all faces again using everyone you have confirmed, then show the new questions">'
                   'Update groups now</button><span class="muted">After some answers, click this so the other groups '
                   'can join the people you confirmed. (Undo isn\'t possible for earlier answers after that.)</span></div>')

        if request.args.get("view") != "pairs":
            # one person at a time, with every group that might be them
            skip = {int(x) for x in request.args.get("skip", "").split(",") if x.isdigit()}
            target, cands = None, []
            for _, b, _ in sugg:
                if b not in skip:
                    cands = groups.candidates(b)
                    if cands:
                        target = b
                        break
            switch = ('<div class="tabs"><span class="tlbl">Show</span><a href="/suggest" class="on">One person at a time</a>'
                      '<a href="/suggest?view=pairs">Pairs</a></div>')
            if target is None:
                msg = ("No questions right now. Naming more people, or updating groups, can bring up new ones."
                       if not skip else 'No more people to ask about. <a href="/suggest"><u>Start again</u></a> '
                                        'to see the ones you skipped.')
                return page("Same person?", f'<h1>Same person?</h1>{switch}<p class="muted">{msg}</p>{regroup}', "suggest")
            tname = groups.info[target]["name"]
            who = escape(tname) if tname else "this person"
            imgs, nph = faces_of(target, 8)
            head = (f'<div class="gtarget"><a class="qside" href="/p/{target}" target="_blank" title="Open in a new tab">'
                    f'<div class="qfaces wide">{imgs}</div></a><div><h2>Which of these are {who}?</h2>'
                    f'<div class="muted">{escape(tname) if tname else "Unnamed group"} · {nph:,} photos · '
                    f'{len(cands)} group{"s" if len(cands) != 1 else ""} that look alike, likeliest first</div></div></div>')
            cards = []
            for k, (pid, s) in enumerate(cands, 1):
                im, n = faces_of(pid)
                likely = s >= thr
                cards.append(f'<div class="gcard{" likely" if likely else ""}" data-gid="{pid}" onclick="gtog(this,event)">'
                             + (f'<kbd class="kb gnum" title="Press {k} to select or unselect">{k}</kbd>' if k <= 9 else "")
                             + f'<div class="qfaces">{im}</div><div class="c"><span>{n:,} photo{"s" if n != 1 else ""} · '
                             f'{"very likely" if likely else "maybe"}</span>'
                             f'<a href="/p/{pid}" target="_blank" title="Open this group in a new tab" '
                             f'onclick="event.stopPropagation()">open ↗</a></div></div>')
            nxt = ",".join(str(x) for x in sorted(skip | {target}))
            body = (f'<h1>Same person?</h1>{switch}'
                    f'<div class="stats"><span><b>{len(sugg):,}</b> questions left</span></div>'
                    f'<details class="help"><summary>How this works</summary><p>Click the groups that are {who}, then '
                    f'<b>Yes for selected, No for the rest</b>: the selected groups are merged into {who}, and you '
                    f'won\'t be asked about the others again. Not sure about some? <b>Yes for selected only</b> '
                    f'leaves the others to be asked again later. ↶ Undo (Ctrl+Z) takes back the last answer.</p></details>{head}'
                    f'<div class="bar"><button onclick="gall(\'.gcard.likely\')">Select very likely <kbd class="kb">L</kbd></button>'
                    f'<button onclick="gall(\'.gcard\')">Select all <kbd class="kb">A</kbd></button>'
                    f'<button onclick="gall(null)">Clear <kbd class="kb">C</kbd></button>'
                    f'<span id="gselc" class="muted"></span><span class="muted kbhint">Keys: 1–9 select a group</span></div>'
                    f'<div class="ggrid">{"".join(cards)}</div>'
                    f'<div class="bar gbar"><button class="pri" onclick="gsend({target},1)">Yes for selected, No for the rest <kbd class="kb">Y</kbd></button>'
                    f'<button data-needg disabled onclick="gsend({target},0)">Yes for selected only <kbd class="kb">O</kbd></button>'
                    f'<a class="btn" href="/suggest?skip={nxt}" id="gskip">Skip {who} <kbd class="kb">S</kbd></a></div>{regroup}'
                    f'<script>todoKeys({{num:i=>{{const c=document.querySelectorAll(".gcard")[i-1];if(c)gtog(c)}},'
                    f'l:()=>gall(".gcard.likely"),a:()=>gall(".gcard"),c:()=>gall(null),y:()=>gsend({target},1),'
                    f'o:()=>{{if(selGroups().length)gsend({target},0)}},s:()=>document.getElementById("gskip").click()}})</script>')
            return page("Same person?", body, "suggest")

        cards = []
        for a, b, s in sugg[:per]:
            ha, _ = side(a)
            hb, nb = side(b)
            q = f"Is this {escape(nb)}?" if nb else "Are these the same person?"
            hint = "Very likely" if s >= thr else "Maybe"
            yes = "Yes, merge" if not nb else f"Yes, it’s {escape(nb)}"
            cards.append(
                f'<div class="qcard"><div class="qhead"><b>{q}</b><span class="muted">{hint}</span></div>'
                f'<div class="qpair">{ha}{hb}</div><div class="bar">'
                f'<button class="pri qy" onclick="api(\'/api/suggest/answer\',{{a:{a},b:{b},same:1}})">{yes} <kbd class="kb">Y</kbd></button>'
                f'<button class="qn" onclick="api(\'/api/suggest/answer\',{{a:{a},b:{b},same:0}})">No, different people <kbd class="kb">N</kbd></button>'
                f'<button class="qs" onclick="this.closest(\'.qcard\').remove()">Skip <kbd class="kb">S</kbd></button></div></div>')
        if cards:
            intro = (f'<p class="muted">{len(sugg):,} pair{"s" if len(sugg) != 1 else ""} of groups look alike. '
                     'Every answer is remembered: <b>Yes</b> merges them, <b>No</b> keeps them apart for good. '
                     'Both answers confirm the groups, so later scans use their faces to sort new photos. '
                     'Click a group to see all of it. New questions can appear after you answer.</p>')
        else:
            intro = ('<p class="muted">No questions right now. Naming more people, or updating groups, '
                     'can bring up new ones.</p>')
        switch = ('<div class="tabs"><span class="tlbl">Show</span><a href="/suggest">One person at a time</a>'
                  '<a href="/suggest?view=pairs" class="on">Pairs</a></div>')
        keys = ('<script>todoKeys({y:()=>qkey(".qy"),n:()=>qkey(".qn"),s:()=>qkey(".qs")})</script>' if cards else "")
        return page("Same person?", f'<h1>Same person?</h1>{switch}{intro}{regroup}<div class="qlist">{"".join(cards)}</div>{keys}', "suggest")

    @app.route("/together")
    def together():
        """Photos that several people are all in (only=1: and no one else)."""
        d = db()
        want = list(dict.fromkeys(int(x) for x in request.args.get("ids", "").split(",") if x.strip().isdigit()))[:PEOPLE_MAX]
        only = request.args.get("only") == "1"
        names = {r["id"]: r["name"] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", want)}
        ids = [i for i in want if i in names]
        covers = {p["id"]: p["cover"] for p in memo("people", lambda: people_summary(d))}

        def make():
            fd, person, po = face_data(d), state(d)[0], photo_order(d)
            ph = None
            for i in ids:
                s = np.unique(fd["photo"][person == i])
                ph = s if ph is None else np.intersect1d(ph, s, assume_unique=True)
            if only:  # no faces of anyone else (ungrouped faces count too)
                ph = np.setdiff1d(ph, np.unique(fd["photo"][~np.isin(person, ids)]), assume_unique=True)
            if len(ph) and len(po["ids"]):
                pos = np.clip(np.searchsorted(po["ids"], ph), 0, len(po["ids"]) - 1)
                ph = ph[np.argsort(po["rank"][pos], kind="stable")]
            return [{"id": int(x), "taken": po["taken"].get(int(x))} for x in ph]
        phs = memo(("together", tuple(ids), only), make) if ids else []

        q = lambda **kw: "/together?" + "&".join(f"{k}={v}" for k, v in
                                                 {"ids": ",".join(map(str, ids)), "only": "1" if only else "",
                                                  "sort": "old" if request.args.get("sort") == "old" else "", **kw}.items() if v)
        chips = "".join(
            '<span class="chip">' + (f'<img src="/face/{covers[i]}.jpg" alt="">' if i in covers else "")
            + f'<a href="/p/{i}">{escape(names[i] or "Unnamed group")}</a>'
            f'<a class="x" href="{q(ids=",".join(str(j) for j in ids if j != i))}" title="Take out">×</a></span>' for i in ids)
        pick = (f'<div class="chips">{chips}<input type="text" id="tadd" data-ids="{",".join(map(str, ids))}" '
                f'placeholder="{"Add someone else…" if ids else "Type a name…"}" autocomplete="off" spellcheck="false"></div>'
                if len(ids) < PEOPLE_MAX else f'<div class="chips">{chips}<span class="muted wmax">Up to {PEOPLE_MAX} people</span></div>')
        if not ids:
            body = ('<h1>Photos together</h1>'
                    '<p class="muted">Pick two or more people to see the photos they\'re all in. '
                    'Type part of a name, ↑↓ and Enter to add someone; Backspace in the empty box takes out the last one.</p>' + pick)
            return page("Together", body, "together")
        nm = [str(escape(names[i] or "Unnamed group")) for i in ids]
        who = nm[0] if len(nm) == 1 else ", ".join(nm[:-1]) + " and " + nm[-1]
        pg, per = pg_arg(), per_arg("photos")
        rows = phs[(pg - 1) * per: pg * per]
        sw = (f'<div class="tabs"><span class="tlbl">Show</span><a href="{q(only="")}" class="{"" if only else "on"}">With anyone else too</a>'
              f'<a href="{q(only="1")}" class="{"on" if only else ""}" title="Only photos where no one else has a face">Just them</a></div>')
        n = len(phs)
        summary = (f'{n:,} photo{"s" if n != 1 else ""} with {"all " if len(ids) > 2 else ("both " if len(ids) == 2 else "")}'
                   f'{who}{" and no one else" if only else ""}' if len(ids) > 1 else f'{n:,} photos of {who}. Add someone else to narrow it down.')
        sp, old = by_time(phs)
        pq = ",".join(map(str, ids))
        them = who if len(ids) == 1 else ("both of them" if len(ids) == 2 else "all of them")
        go = (f'<div class="bar"><div class="btngroup">'
              f'<a class="btn" href="/places?person={pq}" title="Where the photos with {them} were taken">{ic("map", 16)}Places</a>'
              f'<a class="btn" href="/calendar?person={pq}" title="The days with {them} in photos">{ic("calendar", 16)}Calendar</a>'
              f'</div></div>')
        body = (f'<h1>Photos together</h1>{pick}{sw}{go}<p class="muted">{summary}</p>'
                + (photo_grid(sp, pg, per, q(sort=""), old) if rows else '<p class="muted">No photos with all of them.</p>'))
        return page(" + ".join(names[i] or "Unnamed" for i in ids), body, "together")

    UTABS = (("worth", "Worth a look", "Clear faces in photos where people you named are: often relatives and friends."),
             ("other", "Other clear faces", "Clear faces in photos without anyone you named."),
             ("small", "Small or unclear", "Faces too small or blurry to group: mostly background and crowds."),
             ("all", "All", "Every face that isn't in a group."))

    def unsorted_sets(d):
        """Each Unsorted tab's faces (indexes into face_data, clearest first, side-on last)."""
        def make():
            fd, person = face_data(d), state(d)[0]
            st = get_settings(d)
            base = person < 0
            clear = (fd["score"] >= st["min_score"]) & (fd["px"] >= st["min_px"])
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL")], np.int64)
            withn = np.isin(fd["photo"], np.unique(fd["photo"][np.isin(person, named)]))
            order = np.lexsort((-(fd["score"] * np.minimum(fd["px"], 160)), side_faces(d, fd["ids"])))
            want = {"worth": base & clear & withn, "other": base & clear & ~withn, "small": base & ~clear,
                    "all": base}
            return {k: order[m[order]] for k, m in want.items()}
        return memo("unsorted_sets", make)

    @app.route("/unsorted")
    def unsorted():
        d = db()
        tab = request.args.get("show", "worth")
        tab = tab if tab in dict((k, 1) for k, *_ in UTABS) else "worth"
        byph = request.args.get("by") == "photo"
        sets = unsorted_sets(d)
        fd = face_data(d)
        idx = sets[tab]
        q = lambda **kw: "/unsorted?" + "&".join(f"{k}={v}" for k, v in {"show": tab, **({"by": "photo"} if byph else {}), **kw}.items() if v)
        tabs = ('<div class="tabs">' + "".join(
            f'<a href="/unsorted?show={k}{"&by=photo" if byph else ""}" class="{"on" if k == tab else ""}" title="{tip}">{t} '
            f'<span class="muted">{len(sets[k]):,}</span></a>' for k, t, tip in UTABS)
            + f'<a class="tright" href="{q(by="" if byph else "photo")}">{"Show faces" if byph else "Show by photo"}</a></div>')
        help_ = dict((k, tip) for k, _, tip in UTABS)[tab]
        if byph:  # one row per photo: its faces of this tab, and one button for all of them
            per = per_arg("groups")
            pg = pg_arg()
            ph = fd["photo"][idx]
            ups, first, cnt = np.unique(ph, return_index=True, return_counts=True)
            o = np.lexsort((first, -cnt))  # most faces first
            ups, cnt = ups[o], cnt[o]
            total = len(ups)
            rows = []
            for p, n in zip(ups[(pg - 1) * per: pg * per].tolist(), cnt[(pg - 1) * per: pg * per].tolist()):
                allf = fd["ids"][idx[ph == p]].tolist()
                fids = allf[:24]
                btn = (f'<button onclick="delRow({allf})" title="Strangers, a crowd, a poster: removes these faces from Whoto '
                       f'(the photo stays). Undo can bring them back">Delete{f" {n} faces" if n > 1 else ""}</button>')
                rows.append(f'<div class="urow"><a href="/photo/{p}" data-view="{p}" class="uph"><img loading="lazy" src="/thumb/{p}.jpg" alt=""></a>'
                            f'<div class="ufaces">' + "".join(f'<img loading="lazy" src="/face/{f}.jpg" alt="">' for f in fids)
                            + (f'<span class="muted">+{n - len(fids)}</span>' if n > len(fids) else "") + f'</div>{btn}</div>')
            body = (f'<h1>Unsorted faces</h1>{tabs}<p class="muted">{help_} {total:,} photos, the most faces first. '
                    f'Click a photo to open it.</p>' + ("".join(rows) or '<p class="muted">Nothing here.</p>')
                    + pager(pg, total, per, q(), "groups"))
            return page("Unsorted faces", body, "unsorted")
        pg, per = pg_arg(), per_arg("faces")
        total = len(idx)
        sl = idx[(pg - 1) * per: pg * per]
        rows = [{"id": int(i), "photo_id": int(p)} for i, p in zip(fd["ids"][sl], fd["photo"][sl])]
        body = (f'<h1>Unsorted faces</h1>{tabs}<p class="muted">{help_} {total:,} faces, clearest first. '
                f'Select faces (shift-click selects a range) and assign them to someone'
                f', or delete the ones that don\'t matter.</p>'
                f'<div class="bar sticky"><button onclick="selAll()">Select page</button><button data-needsel disabled onclick="selNone()">Clear</button><span id="selc" class="selc"></span><span class="selhint muted">Click faces to select them (shift-click: a range)</span>'
                f'<button data-needsel disabled class="pri" onclick="pickPerson(\'Assign the selected faces to…\').then(p=>p&&selAct(\'/api/faces/assign\',{{ids:[...sel],name:p.name}}))">Assign to…</button>'
                f'<button data-needsel disabled onclick="delSel()" title="Not a face, or a face that shouldn\'t be used at all: removes it from Whoto">Delete faces</button>'
                f'{per_select("faces", per, total)}</div>'
                + (faces_grid(rows) if rows else '<p class="muted">Nothing here.</p>') + pager(pg, total, per, q(), "faces"))
        return page("Unsorted faces", body, "unsorted")

    LEAFLET = '<link rel="stylesheet" href="/lib/leaflet.css"><script src="/lib/leaflet.js"></script>'
    LEAFLET_CLUSTER = '<link rel="stylesheet" href="/lib/MarkerCluster.css"><script src="/lib/leaflet.markercluster.js"></script>'

    def photo_strip(rows, cur=None):
        return '<div class="pstrip">' + "".join(
            f'<a href="/photo/{r[0]}" class="{"cur" if r[0] == cur else ""}" title="{escape(r[1] or "")}">'
            f'<img loading="lazy" src="/thumb/{r[0]}.jpg" alt=""></a>' for r in rows) + '</div>'

    BOX_TIP = {"named": "Named, confirmed by you", "guess": "Named by Whoto’s guess: confirm it if it’s right",
               "unnamed": "A group without a name", "none": "Not in any group yet"}

    @app.route("/photo/<int:phid>")
    def photo(phid):
        d = db()
        ph = d.execute("SELECT * FROM photos WHERE id=?", (phid,)).fetchone()
        if not ph:
            abort(404)
        faces = d.execute("SELECT f.*, p.name, p.hidden FROM faces f LEFT JOIN persons p ON p.id=f.person_id "
                          "WHERE photo_id=? ORDER BY f.x1", (phid,)).fetchall()
        boxes = ""
        for f in faces:
            lbl = escape(f["name"] or ("Unnamed" if f["person_id"] else "?")) + (" ✓" if f["pinned"] else "")
            href = f"/p/{f['person_id']}" if f["person_id"] else "/unsorted"
            kind = "none" if not f["person_id"] else "unnamed" if not f["name"] else "named" if f["pinned"] else "guess"
            boxes += (f'<a class="box {kind}" href="{href}" data-fid="{f["id"]}" data-pid="{f["person_id"] or ""}" '
                      f'data-name="{escape(f["name"] or "")}" data-conf="{f["pinned"]}" title="{BOX_TIP[kind]} · click to select · right-click for options" '
                      f'style="left:{f["x1"] * 100:.2f}%;top:{f["y1"] * 100:.2f}%;'
                      f'width:{(f["x2"] - f["x1"]) * 100:.2f}%;height:{(f["y2"] - f["y1"]) * 100:.2f}%"><span>{lbl}</span></a>')
        nf = len(faces)
        more = ('<details class="more"><summary class="btn" title="More: delete faces">' + ic("more", 16) + 'More</summary><div class="menu" style="left:auto;right:0">'
                + f'<button id="pdelb" class="mdanger" onclick="this.closest(\'details\').open=false;fdel({phid})" '
                f'data-all="For photos of people you don&#39;t know: removes {"every face" if nf > 1 else "the face"} in this photo from '
                f'Whoto. Undo can bring {"them" if nf > 1 else "it"} back."><b>Delete {"all " + str(nf) + " faces" if nf > 1 else "the face"}</b>'
                f'<span>For photos of people you don\'t know: removes {"every face" if nf > 1 else "the face"} in this photo from '
                f'Whoto. Undo can bring {"them" if nf > 1 else "it"} back.</span></button></div></details>' if nf else "")
        bar = (f'<div class="bar"><button onclick="history.back()">← Back</button>'
               f'<span class="pnav" id="pnav" hidden><button id="pprev" title="Previous photo (←)">‹</button>'
               f'<span class="muted" id="ppos"></span><button id="pnext" title="Next photo (→)">›</button></span>'
               f'<button onclick="findFaces({phid},this)" title="Look at this photo again, more closely, for faces the scan missed '
               f'(small or far away). Faces already here and their names are kept">{ic("scan", 16)}Find more faces</button>'
               f'<button onclick="drawFace(document.querySelector(\'.stage[data-zoom]\'))" title="Drag a box around a face Whoto '
               f'didn\'t find, then say who it is">{ic("addbox", 16)}Add a face</button>{more}'
               f'<span id="fselbar" class="fselbar"></span><span class="muted">Click faces to select them · right-click for more · scroll to zoom</span></div>')

        # --- people
        rows = []
        for f in faces:
            nm = f["name"]
            who = (f'<a href="/p/{f["person_id"]}">{escape(nm)}</a>' if nm else
                   f'<a href="/p/{f["person_id"]}" class="muted">Not named yet</a>' if f["person_id"] else '<span class="muted">Not in a group</span>')
            state_ = ('<span class="pok" title="You said this is them">✓ Confirmed</span>' if f["pinned"] and nm else
                      f'<button class="sm" onclick="faceAct(\'confirm\',{f["id"]},{f["person_id"]})" title="Yes, this is {escape(nm)}">✓ Yes</button>'
                      if nm else "")
            rows.append(f'<div class="pperson" data-fid="{f["id"]}"><img src="/face/{f["id"]}.jpg" alt="" loading="lazy">'
                        f'<div class="ppn">{who}{"" if f["pinned"] or not nm else "<span class=muted> · guessed by Whoto</span>"}</div>'
                        f'{state_}<button class="sm" onclick="faceAct(\'name\',{f["id"]},{f["person_id"] or "null"})" '
                        f'title="{"Someone else? " if nm else ""}Say who this is">{"Not them?" if nm else "Name…"}</button></div>')
        named = []
        for f in faces:
            if f["name"] and f["person_id"] not in [x[0] for x in named]:
                named.append((f["person_id"], f["name"]))
        tog = ""
        if len(named) >= 2:
            tog = (f'<a class="plink" href="/together?ids={",".join(str(x[0]) for x in named)}">{ic("venn", 15)}'
                   f'Other photos with {escape(", ".join(x[1] for x in named[:-1]))} and {escape(named[-1][1])} together</a>')
        people = (f'<section><h3>People <span class="muted">{nf}</span></h3>' + "".join(rows) + tog + '</section>' if nf else
                  '<section><h3>People</h3><p class="muted">No faces found. <b>Find more faces</b> looks again more closely, '
                  'or <b>Add a face</b> to draw one.</p></section>')

        # --- when
        taken = ph["taken"]
        day = taken[:10] if taken and re.match(r"\d{4}-\d\d-\d\d", taken) else None
        sameday = d.execute("SELECT id, taken FROM photos WHERE taken >= ? AND taken < ? ORDER BY taken, id",
                            (day, day + "~")).fetchall() if day else []
        when = (f'<section><h3>When</h3><p class="pbig">{escape(nice_date(taken))}</p>'
                + (f'<a class="plink" href="/calendar?d={day}">{ic("together", 15)}All {len(sameday):,} photos from that day</a>'
                   if len(sameday) > 1 else "") + '</section>')

        # --- where
        gp = d.execute("SELECT lat, lon, place FROM photo_gps WHERE photo_id=? AND lat IS NOT NULL", (phid,)).fetchone()
        where, near = "", []
        if gp:
            dl, dlo = 0.009, 0.009 / max(0.05, math.cos(math.radians(gp[0])))  # about 1 km
            cand = d.execute("SELECT g.photo_id, p.taken, g.lat, g.lon FROM photo_gps g JOIN photos p ON p.id=g.photo_id "
                             "WHERE g.lat BETWEEN ? AND ? AND g.lon BETWEEN ? AND ? AND g.photo_id != ?",
                             (gp[0] - dl, gp[0] + dl, gp[1] - dlo, gp[1] + dlo, phid)).fetchall()
            near = sorted((r for r in cand if not (day and (r[1] or "").startswith(day))),
                          key=lambda r: (r[2] - gp[0]) ** 2 + ((r[3] - gp[1]) * math.cos(math.radians(gp[0]))) ** 2)
            where = (f'<section><h3>Where</h3><p class="pbig">{escape(gp["place"] or f"{gp[0]:.4f}, {gp[1]:.4f}")}</p>'
                     f'<div id="mini" class="minimap" title="Show on the big map"></div>{LEAFLET}'
                     f'<script>miniMap({gp[0]},{gp[1]},{phid})</script>'
                     f'<a class="plink" href="/places?photo={phid}">{ic("map", 15)}Show on the map'
                     + (f' · {len(near):,} photos within 1 km on other days' if near else "") + '</a></section>')
        else:  # no location in the file: say so
            where = ('<section><h3>Where</h3><p class="muted">No location saved in this photo '
                     '(the camera or phone didn’t record one).</p></section>')

        # --- camera and file
        exif, real = photo_exif(ph["path"])
        if real:
            exif.append(("Size", f"{real[0]:,} × {real[1]:,} pixels ({real[0] * real[1] / 1e6:.1f} MP)"
                         + (f" · {ph['size'] / 1e6:.1f} MB" if ph["size"] else "")))
        cam = ('<section><h3>Camera</h3><dl class="pdl">' + "".join(f'<dt>{k}</dt><dd>{escape(v)}</dd>' for k, v in exif)
               + '</dl></section>' if exif else "")
        sp = shown_path(ph["path"])
        cut = max(sp.rfind("/"), sp.rfind(chr(92)))  # D:\Photos\a.jpg or /home/me/a.jpg
        folder, fname = sp[:cut], sp[cut + 1:]
        copies = ""
        if COPIES["state"] == "done" and COPIES["key"] == copies_key(d):
            skip = {tuple(r) for r in d.execute("SELECT a, b FROM not_copies")}
            for kind, ms in copy_sets(COPIES["pairs"], skip):
                if phid in ms:
                    others = _in(d, "SELECT id, path, width, height FROM photos WHERE id IN (?)", [m for m in ms if m != phid])
                    copies = (f'<div class="pcopies"><b>{"Copies" if kind == "same" else "Nearly the same shot"} elsewhere:</b>'
                              + "".join(f'<div class="pcopy"><a href="/photo/{o["id"]}"><img src="/thumb/{o["id"]}.jpg" alt=""></a>'
                                        f'<span class="path">{escape(shown_path(o["path"]))}</span>'
                                        f'<button class="sm" onclick="api(\'/api/copies/leaveout\',{{sets:[{{keep:{phid},drop:[{o["id"]}]}}]}})" '
                                        f'title="Keep this photo; leave that one out of Whoto (the file isn\'t touched; Undo brings it back)">'
                                        f'Leave out that one</button></div>' for o in others) + '</div>')
                    break
        filesec = (f'<section><h3>File</h3><p class="pfile"><b>{escape(fname)}</b><br><span class="path">{escape(folder)}</span></p>'
                   f'<button onclick="reveal({phid},this)" title="Open the folder with this photo selected">Show in folder</button>'
                   f'{copies}</section>')

        # --- strips under the photo
        under = ""
        if len(sameday) > 1:
            i = next((k for k, r in enumerate(sameday) if r[0] == phid), 0)
            lo = max(0, min(i - 12, len(sameday) - 30))
            under += (f'<div class="shead"><h3>Same day</h3><span class="muted">{len(sameday):,} photos</span>'
                      f'<a href="/calendar?d={day}">See all</a></div>' + photo_strip(sameday[lo:lo + 30], phid))
        if near:
            under += (f'<div class="shead"><h3>Nearby</h3><span class="muted">{len(near):,} photos within 1 km, other days</span>'
                      f'<a href="/places?photo={phid}">Show on the map</a></div>' + photo_strip(near[:30]))

        body = (bar + '<div class="pdet"><div class="pmain">'
                f'<div class="zwrap"><div class="stage" data-zoom data-id="{phid}"><img src="/img/{phid}.jpg" draggable="false">{boxes}</div></div>'
                + ('<div class="boxkey"><span><i class="k-named"></i>named</span><span><i class="k-guess"></i>guessed</span>'
                   '<span><i class="k-unnamed"></i>no name yet</span><span><i class="k-none"></i>no group</span></div>' if faces else '')
                + f'{under}</div><aside class="pinfo">{people}{when}{where}{cam}{filesec}</aside></div>'
                f'<script>photoNav({phid})</script>')
        return page(os.path.basename(ph["path"]), body)

    WEEK = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    SHOW_WHAT = {"": "", "people": " with people", "named": " with people you named"}
    DAY_RE = r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])"

    PEOPLE_MAX = 5  # people picked at once (Photos together, Calendar, Places)

    def people_arg(d, key="person"):
        """[(id, name)] from ?person=1,2,3: the people picked (up to PEOPLE_MAX, ones that exist)."""
        want = list(dict.fromkeys(int(x) for x in request.args.get(key, "").split(",") if x.strip().isdigit()))[:PEOPLE_MAX]
        names = {r["id"]: r["name"] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", want)} if want else {}
        return [(i, names[i] or "Unnamed group") for i in want if i in names]

    def who_text(ppl):
        nm = [n for _, n in ppl]
        return nm[0] if len(nm) == 1 else ", ".join(nm[:-1]) + " and " + nm[-1]

    def who_bar(d, param, ppl, label=""):
        """The people picked, like Photos together: a chip each (× takes them out), then a box to type the next
        name (↑↓ Enter; Backspace in the empty box takes out the last one). Up to PEOPLE_MAX."""
        covers = pick_covers(d, [i for i, _ in ppl])
        chips = "".join('<span class="chip">' + (f'<img src="/face/{covers[i]}.jpg" alt="">' if covers.get(i) else "")
                        + f'<a href="/p/{i}">{escape(n)}</a>'
                        f'<button class="x wx" title="Take {escape(n)} out" data-param="{param}" data-id="{i}" onclick="whoDel(this)">×</button></span>'
                        for i, n in ppl)
        box = (f'<input type="text" class="whoin" data-param="{param}" autocomplete="off" spellcheck="false" '
               f'placeholder="{"Add someone else…" if ppl else "Type a name to see only their photos…"}" '
               f'title="Only the photos all of them are in">' if len(ppl) < PEOPLE_MAX else
               f'<span class="muted wmax">Up to {PEOPLE_MAX} people</span>')
        return f'<div class="chips whochips">{chips}{box}</div>'

    def pick_covers(d, ids):
        """{person id: face shown next to their name} for a few people, without building the whole People summary."""
        if not ids:
            return {}
        hit = memos.get("people")  # already built (the People page was opened): use it
        if hit:
            return {r["id"]: r["cover"] for r in hit[1] if r["id"] in ids}
        out = {r["id"]: r["cover"] for r in memo("named", lambda: named_people(d)) if r["id"] in ids}
        for i in ids:
            if i not in out:  # an unnamed group
                r = d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY IFNULL(turn,9)<?, pinned DESC, "
                              "score*MIN(px,160) DESC LIMIT 1", (i, SIDE_TURN)).fetchone()
                if r:
                    out[i] = r[0]
        return out

    def cal_sql(show, who):
        """SQL keeping only the photos (alias p) of the Show filter, and that all of these people (`who`) are in."""
        ids = (who,) if isinstance(who, int) else (who or ())
        return show_sql(show, "p") + "".join(f" AND EXISTS(SELECT 1 FROM faces cf{k} WHERE cf{k}.photo_id=p.id AND cf{k}.person_id={int(i)})"
                                             for k, i in enumerate(ids))

    def cal_photos(d, show, who=None):
        """The photos of the Show filter that all of these people (`who`) are in: a numpy array of ids, or None for all.
        From the face cache (in the database this is one subquery per photo: seconds on a big library)."""
        ids = (who,) if isinstance(who, int) else tuple(who or ())
        fd, person = face_data(d), state(d)[0]
        keep = None
        for i in ids:
            ph = np.unique(fd["photo"][person == i])
            keep = ph if keep is None else np.intersect1d(keep, ph, assume_unique=True)
        if not ids and show:
            if show == "people":
                ph = np.unique(fd["photo"])
            else:  # named: anyone with a name (hidden too, like show_sql)
                named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL")], np.int64)
                ph = np.unique(fd["photo"][np.isin(person, named)])
            keep = ph
        return keep

    def cal_info(d, show, who=None):
        """(days, photos without a readable date, candidates, faces). days: {'YYYY-MM-DD': (photos that day, its
        picture, picture has someone you named)} for every day with photos. The picture: the best photo with someone
        you named (if there is one that day), else the best of the day (see cal_best). candidates: {day: [(score,
        photo)]}, the 4 best by what's known without looking (cal_best then looks at their faces); faces: {photo:
        the biggest face of someone you named}."""
        def make():
            po, fd, person = photo_order(d), face_data(d), state(d)[0]
            nn = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")], np.int64)
            ni = np.nonzero(np.isin(person, nn))[0]
            named = set(np.unique(fd["photo"][ni]).tolist())
            # how good a photo looks without opening it: its size (screenshots lose), and its biggest named face
            q = po.get("q")
            if q is None:  # photos change only in a scan
                q = po["q"] = {r[0]: 0.35 * min(max(math.log2(max(r[1], 1) / 3e5) / math.log2(8e6 / 3e5), 0), 1) - (0.3 if r[2] else 0)
                               for r in d.execute("SELECT id, IFNULL(width, 0) * IFNULL(height, 0), lower(path) LIKE '%.png' FROM photos")}
            o = ni[np.argsort(fd["px"][ni], kind="stable")]  # the biggest face of each photo last: it wins below
            bf = dict(zip(fd["photo"][o].tolist(), fd["ids"][o].tolist()))
            bpx = dict(zip(fd["photo"][o].tolist(), fd["px"][o].tolist()))
            bsc = dict(zip(fd["photo"][o].tolist(), fd["score"][o].tolist()))
            ph_, cnt_ = np.unique(fd["photo"][ni], return_counts=True)
            cnt = dict(zip(ph_.tolist(), cnt_.tolist()))
            lp300 = math.log2(300) - 5
            pre = lambda p: q.get(p, 0) + ((0.45 * min(max((math.log2(max(bpx[p], 1)) - 5) / lp300, 0), 1) + 0.2 * bsc[p]
                                           + 0.05 * min(cnt[p] - 1, 2)) if p in bpx else 0)
            keep = cal_photos(d, show, who)
            keep_s = None if keep is None else set(keep.tolist())
            out, ok = {}, {}
            for t, pid in po["bytime"]:
                if keep_s is not None and pid not in keep_s:
                    continue
                day = t[:10]
                if day not in ok:
                    ok[day] = bool(re.fullmatch(DAY_RE, day))
                if not ok[day]:
                    continue
                v = out.get(day)
                if v is None:
                    v = out[day] = [0, [], []]
                v[0] += 1
                v[1].append(pid)
                if pid in named:
                    v[2].append(pid)
            days, cands = {}, {}
            for k, (n, alls, ns) in out.items():
                c = cands[k] = sorted(((pre(p), p) for p in (ns or alls)), reverse=True)[:4]
                days[k] = (n, c[0][1], bool(ns))
            good = len(po["good"]) if keep is None else len(np.intersect1d(po["good"], keep, assume_unique=True))
            return days, max(good - sum(v[0] for v in days.values()), 0), cands, bf
        return memo(("cal", show, who), make)

    CAL_SEED = random.getrandbits(32)  # the Calendar's pictures: another of the best each time Whoto starts
    QFACE = {}  # face id -> (sharpness 0..1, too dark / bright: minus): face pictures never change

    def face_q(d, fids):
        need = [f for f in set(fids) if f not in QFACE]
        for fid, th in (_in(d, "SELECT id, thumb FROM face_blobs WHERE id IN (?)", need) if need else ()):
            sh, lt = 0.5, 0.0
            a = cv2.imdecode(np.frombuffer(th, np.uint8), cv2.IMREAD_GRAYSCALE) if th else None
            if a is not None and a.size:
                g = cv2.resize(a, (112, 112))
                v, br = cv2.Laplacian(g, cv2.CV_64F).var(), float(g.mean())
                sh = min(max(math.log(max(v, 1) / 30) / math.log(1000 / 30), 0), 1)
                lt = -0.3 * min(max((70 - br) / 40, 0), 1) - 0.2 * min(max((br - 190) / 40, 0), 1)
            QFACE[fid] = (sh, lt)
        return QFACE

    def cal_best(d, show, who, ks):
        """The best photo of these days: of their candidates (cal_info), the one that also has the sharpest, best lit
        face of someone you named (or one nearly as good, so the pictures change a little from start to start)."""
        _, _, cands, bf = cal_info(d, show, who)
        cs = [c for k in ks for c in cands.get(k, ())]
        if not cs:
            return None
        fq = face_q(d, [bf[p] for _, p in cs if p in bf])
        def score(c):
            sh, lt = fq.get(bf.get(c[1]), (0.5, 0.0))
            return c[0] + 0.5 * sh + lt
        sc = [(score(c), c[1]) for c in cs]
        top = max(x for x, _ in sc)
        # any of the ones nearly as good: a new pick each time Whoto starts, the same while it runs
        return random.Random(f"{CAL_SEED}/{ks[0]}/{len(ks)}").choice(sorted(p for x, p in sc if x >= top - 0.08))

    def cal_days(d, show, who=None):
        return cal_info(d, show, who)[0]

    @app.route("/calendar")
    def calendar_page():
        import calendar as _cal
        import bisect
        d = db()
        show = show_arg()
        ppl = people_arg(d)
        person = tuple(i for i, _ in ppl)  # only the photos all of them are in
        pname = who_text(ppl) if ppl else ""
        show = "" if person else show
        days = cal_days(d, show, person or None)
        sq = (f"&show={show}" if show else "") + (f"&person={','.join(map(str, person))}" if person else "")
        what = f" with {escape(pname)}" if person else SHOW_WHAT[show]
        today = time.strftime("%Y-%m-%d")
        plural = lambda n, w="photo": f"{n:,} {w}{'' if n == 1 else 's'}"
        url = lambda q: f"/calendar?{q}{sq}" if q else ("/calendar" + ("?" + sq[1:] if sq else ""))
        pbar = who_bar(d, "person", ppl, "Whose photos")

        def stabs(q):
            if person:
                return pbar
            return pbar + ('<div class="tabs"><span class="tlbl">Show</span>' + "".join(
                f'<a href="/calendar?{q + "&" if q else ""}{"show=" + k if k else ""}" class="{"on" if k == show else ""}">{t}</a>'
                for k, t in SHOWS) + '</div>')

        def crumb(*parts):
            return ('<div class="calcrumb">' + " › ".join(
                f'<a href="{u}">{escape(t)}</a>' if u else f'<b>{escape(t)}</b>' for t, u in parts) + '</div>')

        def keys(prev, nxt, what_):  # ← → go to the previous / next one
            return (f'<script>calKeys({json.dumps(prev)},{json.dumps(nxt)})</script>'
                    + (f'<span class="calhint">← → keys: {what_}</span>' if prev or nxt else ""))

        cands = cal_info(d, show, person or None)[2]
        best = lambda ks: cal_best(d, show, person or None, ks)

        def cover(ks):  # the best picture of these days (of the 8 days that look best, with someone you named)
            pool = [k for k in ks if days[k][2]] or ks
            return best(sorted(pool, key=lambda k: -cands[k][0][0])[:8])
        mname = lambda k: f"{_cal.month_name[int(k[5:7])]} {k[:4]}"
        dname = lambda k: f"{int(k[8:])} {_cal.month_name[int(k[5:7])]}"
        longname = lambda k: nice_date(k + " 00:00:00").split(",")[0]
        allk = sorted(days)
        years = sorted({k[:4] for k in days}, reverse=True)
        if not years:
            body = ('<h1>Calendar</h1>' + stabs("") + f'<p class="muted">No photos{what} with a date yet.</p>')
            return page("Calendar" + (f" · {pname}" if person else ""), body, "calendar")

        # ---- one day: all its photos, who's in them, and the same day in other years
        day = request.args.get("d", "")
        if re.fullmatch(DAY_RE, day):
            ppl = d.execute("SELECT q.id, q.name, COUNT(DISTINCT p.id) FROM photos p JOIN faces f ON f.photo_id=p.id "
                            "JOIN persons q ON q.id=f.person_id WHERE p.taken >= ? AND p.taken < ? AND q.name IS NOT NULL "
                            "AND q.hidden=0" + cal_sql(show, person) + " GROUP BY q.id ORDER BY 3 DESC, q.name", (day, day + "~")).fetchall()
            w = request.args.get("who", "")
            who = int(w) if w.isdigit() and int(w) in {r[0] for r in ppl} else None
            wq = f"&who={who}" if who else ""
            phs = [{"id": r[0], "taken": r[1]} for r in d.execute(
                "SELECT p.id, p.taken FROM photos p WHERE p.taken >= ? AND p.taken < ?" + cal_sql(show, person)
                + (" AND EXISTS(SELECT 1 FROM faces wf WHERE wf.photo_id=p.id AND wf.person_id=?)" if who else "")
                + " ORDER BY p.taken DESC, p.id DESC", (day, day + "~") + ((who,) if who else ()))]
            old = request.args.get("sort") == "old"
            if old:
                phs.reverse()
            i, j = bisect.bisect_left(allk, day), bisect.bisect_right(allk, day)
            prv = allk[i - 1] if i > 0 else None
            nxt = allk[j] if j < len(allk) else None
            nav = ('<div class="calnav">'
                   + (f'<a class="btn" href="{url("d=" + prv)}" title="The day before with photos">‹ {escape(longname(prv))}</a>' if prv else "")
                   + (f'<a class="btn" href="{url("d=" + nxt)}" title="The next day with photos">{escape(longname(nxt))} ›</a>' if nxt else "")
                   + keys(prv and url("d=" + prv), nxt and url("d=" + nxt), "the day before / after") + '</div>')
            mdays = [k for k in allk if k.startswith(day[:7])]
            strip = (f'<div class="cstrip"><span class="tlbl">{_cal.month_name[int(day[5:7])]}</span>' + "".join(
                f'<a class="cd{" on" if k == day else ""}{" today" if k == today else ""}" href="{url("d=" + k)}" '
                f'title="{escape(longname(k))}: {plural(days[k][0])}">{int(k[8:])}</a>' for k in mdays) + '</div>') if len(mdays) > 1 else ""
            covers = {r["id"]: r["cover"] for r in memo("people", lambda: people_summary(d))}
            chips = ""
            if ppl:
                chips = ('<div class="cppl"><span class="tlbl">Who</span>'
                         f'<a class="cpp all{"" if who else " on"}" href="{url("d=" + day)}">Everyone</a>'
                         + "".join(f'<a class="cpp{" on" if pid_ == who else ""}{" xtra" if ix >= 12 and pid_ != who else ""}" '
                                   f'href="{url(f"d={day}&who={pid_}")}" title="Only the photos with {escape(nm)}">'
                                   + (f'<img src="/face/{covers[pid_]}.jpg" alt="">' if covers.get(pid_) else "")
                                   + f'{escape(nm)} <span class="muted">{n_:,}</span></a>' for ix, (pid_, nm, n_) in enumerate(ppl))
                         + (f'<button class="cpp all cmore" onclick="this.parentNode.classList.add(\'open\')">+{len(ppl) - 12} more</button>'
                            if len(ppl) > 12 else "") + '</div>')
            other = [k for k in reversed(allk) if k[5:] == day[5:] and k != day]
            otd = ('<div class="cppl"><span class="tlbl">Same day in other years</span>' + "".join(
                f'<a class="cpp all" href="{url("d=" + k)}" title="{escape(longname(k))}">{k[:4]} <span class="muted">{days[k][0]:,}</span></a>'
                for k in other[:12]) + '</div>') if other else ""
            n_all = days.get(day, (0,))[0]
            whoname = next((nm for pid_, nm, _ in ppl if pid_ == who), "")
            title = longname(day)
            body = (crumb(("Calendar", url("")), (day[:4], url("y=" + day[:4])), (_cal.month_name[int(day[5:7])], url("m=" + day[:7])), (dname(day), ""))
                    + f'<h1>{escape(title)}{" · Today" if day == today else ""}</h1>{nav}{strip}{chips}{otd}{stabs("d=" + day + wq)}'
                    + (f'<p class="muted">{plural(len(phs))} with {escape(whoname)}, of {plural(n_all)}{what} that day.</p>' if who else
                       f'<p class="muted">{plural(len(phs))}{what} taken that day.</p>')
                    + (photo_grid(phs, pg_arg(), per_arg("photos"), url(f"d={day}{wq}"), old) if phs else ""))
            return page(title + (f" · {pname}" if person else ""), body, "calendar")

        # ---- one month: a picture for each day
        mm = request.args.get("m", "")
        if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", mm):
            yy, mo = int(mm[:4]), int(mm[5:])
            first, nd = _cal.monthrange(yy, mo)
            mkeys = sorted({k[:7] for k in days})
            i, j = bisect.bisect_left(mkeys, mm), bisect.bisect_right(mkeys, mm)
            prv = mkeys[i - 1] if i > 0 else None
            nxt = mkeys[j] if j < len(mkeys) else None
            mdays = [k for k in allk if k.startswith(mm)]
            tot = sum(days[k][0] for k in mdays)
            cells = "".join(f'<div class="cw">{w_}</div>' for w_ in WEEK) + "<div></div>" * first
            for dd in range(1, nd + 1):
                k = f"{mm}-{dd:02d}"
                td = " today" if k == today else ""
                if k in days:
                    n, ph = days[k][0], best([k])
                    cells += (f'<a class="cday{td}" href="{url("d=" + k)}" title="{escape(longname(k))}: {plural(n)}">'
                              f'<img loading="lazy" src="/thumb/{ph}.jpg" alt=""><span class="dn">{dd}</span><span class="dc">{n:,}</span></a>')
                else:
                    cells += f'<div class="cday empty{td}"><span class="dn">{dd}</span></div>'
            nav = ('<div class="calnav">'
                   + (f'<a class="btn" href="{url("m=" + prv)}">‹ {mname(prv)}</a>' if prv else "")
                   + (f'<a class="btn" href="{url("m=" + nxt)}">{mname(nxt)} ›</a>' if nxt else "")
                   + keys(prv and url("m=" + prv), nxt and url("m=" + nxt), "the month before / after") + '</div>')
            body = (crumb(("Calendar", url("")), (mm[:4], url("y=" + mm[:4])), (_cal.month_name[mo], ""))
                    + f'<h1>{mname(mm)}</h1>{nav}{stabs("m=" + mm)}'
                    + (f'<p class="muted">{plural(tot)}{what} on {plural(len(mdays), "day")} this month. Click a day to see its photos.</p>'
                       if tot else f'<p class="muted">No photos{what} this month.</p>')
                    + f'<div class="cmonth">{cells}</div>')
            return page(mname(mm) + (f" · {pname}" if person else ""), body, "calendar")

        # no date, or one that can't be read
        nodate = cal_info(d, show, person or None)[1]
        nodate_txt = (f' {plural(nodate)} without a date {"isn&#39;t" if nodate == 1 else "aren&#39;t"} on the calendar.' if nodate else "")
        ycount = {}
        for k, v in days.items():
            ycount[k[:4]] = ycount.get(k[:4], 0) + v[0]

        # ---- one year: twelve small months, each day shaded by how many photos
        yr = request.args.get("y", "")
        if yr in years:
            yi = years.index(yr)
            older = years[yi + 1] if yi + 1 < len(years) else None
            newer = years[yi - 1] if yi > 0 else None
            sel = ('<select title="Go to a year" onchange="location.href=\'/calendar?y=\'+this.value+\'' + sq + '\'">'
                   + "".join(f'<option value="{y_}"{" selected" if y_ == yr else ""}>{y_} ({ycount[y_]:,})</option>' for y_ in years)
                   + '</select>')
            nav = ('<div class="calnav">'
                   + (f'<a class="btn" href="{url("y=" + older)}">‹ {older}</a>' if older else "")
                   + sel + (f'<a class="btn" href="{url("y=" + newer)}">{newer} ›</a>' if newer else "")
                   + keys(older and url("y=" + older), newer and url("y=" + newer), "the year before / after") + '</div>')
            months_ = []
            for mo in range(1, 13):
                mk = f"{yr}-{mo:02d}"
                first, nd = _cal.monthrange(int(yr), mo)
                g = "".join(f'<span class="cw">{w_[0]}</span>' for w_ in WEEK) + "<span></span>" * first
                mt = 0
                for dd in range(1, nd + 1):
                    k = f"{mk}-{dd:02d}"
                    td = " today" if k == today else ""
                    if k in days:
                        n = days[k][0]
                        mt += n
                        lv = 1 if n == 1 else 2 if n <= 5 else 3 if n <= 20 else 4 if n <= 60 else 5
                        g += f'<a class="cd l{lv}{td}" href="{url("d=" + k)}" title="{escape(longname(k))}: {plural(n)}">{dd}</a>'
                    else:
                        g += f'<span class="cd{td}">{dd}</span>'
                hd = (f'<a class="cmt" href="{url("m=" + mk)}" title="See the month">{_cal.month_name[mo]} <span class="muted">{mt:,}</span></a>'
                      if mt else f'<span class="cmt muted">{_cal.month_name[mo]}</span>')
                months_.append(f'<div class="cmon">{hd}<div class="cgrid">{g}</div></div>')
            legend = ('<div class="calleg">Fewer' + "".join(f'<span class="cd l{i}"></span>' for i in range(1, 6)) + 'More photos</div>')
            body = (crumb(("Calendar", url("")), (yr, ""))
                    + f'<h1>{yr}</h1>{nav}{stabs("y=" + yr)}'
                    f'<p class="muted">{plural(ycount[yr])}{what} in {yr}. Click a day to see its photos, '
                    f'or a month for a picture of each day.</p>{legend}<div class="calyear">{"".join(months_)}</div>')
            return page(f"Calendar {yr}" + (f" · {pname}" if person else ""), body, "calendar")

        # ---- every year, and the same day in earlier years
        otd = [k for k in reversed(allk) if k[5:] == today[5:]]
        otd_html = ""
        if otd:
            cards = []
            for k in otd[:12]:
                ago = int(today[:4]) - int(k[:4])
                lbl = "Today" if ago == 0 else ("1 year ago" if ago == 1 else f"{ago} years ago")
                cards.append(f'<a href="{url("d=" + k)}" title="{escape(longname(k))}"><img loading="lazy" src="/thumb/{best([k])}.jpg" alt="">'
                             f'<b>{k[:4]}</b><span>{lbl} · {plural(days[k][0])}</span></a>')
            otd_html = (f'<h2 class="calh2">On this day, {escape(dname(today))}</h2><div class="cotd">{"".join(cards)}</div>')
        ycards = []
        for y_ in years:
            yk = [k for k in allk if k.startswith(y_)]
            per_m = [0] * 12
            for k in yk:
                per_m[int(k[5:7]) - 1] += days[k][0]
            top = max(per_m) or 1
            bars = "".join(f'<i class="{"" if c_ else "z"}" style="height:{max(8, round(100 * c_ / top)) if c_ else 8}%" '
                           f'title="{_cal.month_name[m_ + 1]}: {plural(c_)}"></i>' for m_, c_ in enumerate(per_m))
            ycards.append(f'<a class="cyc" href="{url("y=" + y_)}"><img loading="lazy" src="/thumb/{cover(yk)}.jpg" alt="">'
                          f'<div class="cyb"><div class="cyy">{y_}</div><div class="cyn">{plural(ycount[y_])} · {plural(len(yk), "day")}</div>'
                          f'<div class="cbars">{bars}</div></div></a>')
        tot = sum(ycount.values())
        body = (f'<h1>Calendar{" · " + escape(pname) if person else ""}</h1>' + stabs("")
                + f'<p class="muted">{plural(tot)}{what} over {plural(len(years), "year")}. Click a year to see its days.{nodate_txt}</p>'
                + otd_html + '<h2 class="calh2">Years</h2>' + f'<div class="cyears">{"".join(ycards)}</div>')
        return page("Calendar" + (f" · {pname}" if person else ""), body, "calendar")

    @app.route("/api/search")
    def api_search():
        """The top search box, besides people: years, months and days (to the Calendar), and places (to Places)."""
        import calendar as _cal
        d = db()
        q = " ".join((request.args.get("q") or "").split())
        ql = q.lower()
        if not q:
            return jsonify([])
        days = cal_days(d, "")
        yc, mc = {}, {}
        for k, v in days.items():
            yc[k[:4]] = yc.get(k[:4], 0) + v[0]
            mc[k[:7]] = mc.get(k[:7], 0) + v[0]
        out = []
        months = {}
        for i in range(1, 13):
            months[_cal.month_name[i].lower()] = i
            months[_cal.month_abbr[i].lower()] = i

        def month_no(w):
            w = w.rstrip(".")
            if w.isdigit():
                return int(w) if 1 <= int(w) <= 12 else None
            hit = [i for nm, i in months.items() if len(w) >= 3 and nm.startswith(w)]
            return hit[0] if hit else None

        def add_month(y, mo):
            k = f"{y}-{mo:02d}"
            if mo and k in mc:
                out.append(dict(kind="date", label=f"{_cal.month_name[mo]} {y}", n=mc[k], url=f"/calendar?m={k}"))
        m_ = re.fullmatch(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", ql)
        if m_:
            k = f"{m_[1]}-{int(m_[2]):02d}-{int(m_[3]):02d}"
            if k in days:
                out.append(dict(kind="date", label=nice_date(k + " 00:00:00").split(",")[0], n=days[k][0], url=f"/calendar?d={k}"))
        for pat, yi, mi in ((r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*月?", 1, 2), (r"(\d{1,2})\s*[-/.]\s*(\d{4})", 2, 1),
                            (r"([a-z]+)\.?\s+(\d{4})", 2, 1), (r"(\d{4})\s+([a-z]+)", 1, 2)):
            m_ = re.fullmatch(pat, ql)
            if m_:
                mo = month_no(m_[mi])
                if mo:
                    add_month(m_[yi], mo)
        m_ = re.fullmatch(r"(\d{2,4})\s*年?", ql)
        if m_:
            for y in sorted((y for y in yc if y.startswith(m_[1])), reverse=True)[:5]:
                out.append(dict(kind="date", label=y, n=yc[y], url=f"/calendar?y={y}"))
        if len(ql) >= 2 and not ql.isdigit():
            plist = memo("place_list", lambda: d.execute(
                "SELECT place, COUNT(*), MIN(lat), MIN(lon), MAX(lat), MAX(lon) FROM photo_gps "
                "WHERE place IS NOT NULL AND lat IS NOT NULL GROUP BY place").fetchall())
            agg = {}
            for place, n, s_, w_, n_, e_ in plist:
                parts = place.split(", ")
                for i, part in enumerate(parts):
                    pl = part.lower()
                    if ql in pl:
                        a = agg.setdefault(", ".join(parts[i:]), [0, 90.0, 180.0, -90.0, -180.0, pl.startswith(ql) or pl.startswith("near " + ql)])
                        a[0] += n
                        a[1], a[2], a[3], a[4] = min(a[1], s_), min(a[2], w_), max(a[3], n_), max(a[4], e_)
                        break
            for key, (n, s_, w_, n_, e_, starts) in sorted(agg.items(), key=lambda kv: (not kv[1][5], -kv[1][0]))[:6]:
                out.append(dict(kind="place", label=key, n=n, url=f"/places?box={s_:.5f},{w_:.5f},{n_:.5f},{e_:.5f}"))
        return jsonify(out[:10])

    @app.route("/day/<day>")
    def day_page(day):
        show = show_arg()
        return redirect(f"/calendar?d={day}" + (f"&show={show}" if show else ""))

    NOPEOPLE = "p.nfaces=0 AND p.error IS NULL"

    @app.route("/photos")
    def all_photos():
        """Every photo in the library, newest first (duplicates too: they're only left out when you say so)."""
        d = db()
        po = photo_order(d)

        def make():
            ids = po["ids"][np.argsort(po["rank"], kind="stable")]  # rank: place when sorted newest first, undated last
            ids = ids[np.isin(ids, po["good"])]  # files that can't be opened (damaged, or not really photos) have nothing to show
            return [{"id": int(i), "taken": po["taken"].get(int(i))} for i in ids.tolist()]
        phs = memo(("allphotos", len(po["ids"])), make)
        phs, old = by_time(phs)
        nod = sum(1 for r in phs if not month_of(r))
        bad = len(po["ids"]) - len(phs)
        body = ('<h1>Photos</h1>'
                '<div class="chips whochips"><input type="text" id="tadd" data-ids="" data-go="/together" data-nofocus="1" '
                'placeholder="Who? Type names to see the photos they’re in together…" autocomplete="off" spellcheck="false"></div>'
                f'<p class="muted">All {len(phs):,} photos in your library, {"oldest" if old else "newest"} first, duplicates included'
                + (f' ({nod:,} without a date are at the end)' if nod else "") + '.'
                + (f' {bad:,} files that can’t be opened (damaged, or not really photos) aren’t shown.' if bad else "") + '</p>'
                + (photo_grid(phs, pg_arg(), per_arg("photos"), "/photos", old) if phs else
                   '<p class="muted">No photos yet: add a folder on <a href="/folders">Folders</a>.</p>'))
        return page("Photos", body, "photos")

    @app.route("/nopeople")
    def nopeople():
        d = db()
        phs = memo("nopeople", lambda: [{"id": r[0], "taken": r[1]} for r in d.execute(
            f"SELECT p.id, p.taken FROM photos p WHERE {NOPEOPLE} ORDER BY p.taken IS NULL, p.taken DESC, p.id DESC")])
        phs, old = by_time(phs)
        body = ('<h1>Photos without people</h1>'
                f'<p class="muted">{len(phs):,} photos where Whoto found no faces: places, things, screenshots … '
                'Some may have people it missed: small, far away, turned away or in the dark. '
                'To check one, open it and click <b>Find more faces</b>, or draw a box with <b>Add a face</b>. '
                'They still show on <a href="/places">Places</a> and on the day pages.</p>'
                + (photo_grid(phs, pg_arg(), per_arg("photos"), "/nopeople", old) if phs else ""))
        return page("Photos without people", body)

    @app.route("/todo")
    def todo():
        """Everything left to sort out, in a sensible order, with one button each. The two slow counts
        (questions and faces to check) are filled in by /api/todo/counts after the page shows."""
        d = db()
        people = memo("people", lambda: people_summary(d))
        small = sum(1 for r in people if not r["name"] and not r["hidden"] and is_stranger(r, 10))
        big = sum(1 for r in people if not r["name"] and not r["hidden"] and not is_stranger(r, 10))
        unsorted_n = len(unsorted_sets(d)["worth"])
        changes = d.execute("SELECT COUNT(*) FROM undo").fetchone()[0]
        lr = d.execute("SELECT v FROM meta WHERE k='last_regroup'").fetchone()
        last = json.loads(lr[0])["time"] if lr else None

        TICON = {"copies": "copy", "q": "merge", "check": "scan", "name": "pen", "strangers": "userx", "unsorted": "inbox", "update": "refresh"}

        def task(key, num, title, text, btn, href=None, onclick=None, done_text="Nothing to do here"):
            n = "…" if num is None else f"{num:,}"
            act = (f'<a class="btn pri" href="{href}">{btn}</a>' if href else f'<button class="pri" onclick="{onclick}">{btn}</button>')
            return (f'<div class="task{" done" if num == 0 else ""}" id="t-{key}"><div class="ticon">{ic(TICON[key], 22)}</div><div class="tnum">{n}</div>'
                    f'<div class="ttext"><div class="ttitle">{title}</div><div class="muted">{text}</div>'
                    f'<div class="tdone muted">✓ {done_text}</div></div><div class="tact">{act}</div></div>')
        tasks = [
            task("q", None, "Same person?", "Groups that look like someone you named. Say yes or no and they're merged "
                 "(or never asked again).", "Answer", "/suggest", done_text="No questions right now"),
            task("check", None, "Faces to check", "Faces in your named people that might be someone else, one at a time: "
                 "yes, no or someone else (keys Y, N, S).", "Start checking", "/check",
                 done_text="All faces of your named people look right"),
            task("name", big, "Groups to name", "Unnamed groups seen in more than 10 photos, on more than one day: probably people you know. "
                 "Open one and type a name.", "Name them", "/strangers?max=0&sort=most", done_text="Every big group has a name"),
            task("copies", None, "Duplicate photos", "The same photo in more than one folder counts everyone in it twice. "
                 "Leave out the extra copies (your files aren't touched).", "Check them", "/copies",
                 done_text="No copies found"),
            task("strangers", small, "Strangers to clean up", "Small unnamed groups (10 photos or fewer), or seen on one day only: mostly people in the "
                 "background. Hide them, or delete their faces.", "Clean up", "/strangers", done_text="No small groups left"),
            task("unsorted", unsorted_n, 'Unsorted faces <span class="tag opt">optional</span>',
                 "Clear faces not in any group, in photos where people you named are: often relatives and friends. "
                 "Assign the ones you care about; delete the rest.", "Sort them", "/unsorted",
                 done_text="Nothing worth a look left"),
            task("update", changes, "Update groups",
                 (f"{changes:,} change{'s' if changes != 1 else ''} since the last update"
                  + (f" ({escape(last)})" if last else "") + ". Sorts every face that isn't confirmed again, using "
                  "everything you've named and confirmed: faces can join the right people and new questions appear. "
                  "<b>Undo can't go back past an update.</b>"),
                 "Update groups", onclick="updateGroups()", done_text="Up to date"),
        ]
        body = ('<h1>To do</h1>' + new_photos_note(d) + '<p class="muted">Work from the top down. Every step can be undone with ↶ Undo '
                '(except updating groups).</p><div class="tasks">' + "".join(tasks) + '</div>'
                '<script>todoCounts();todoCopies()</script>')
        return page("To do", body, "todo")

    def check_queue(d):
        """Faces of named people you haven't confirmed, the least sure first: [(fit, face id, person id)]."""
        def make():
            fd = face_data(d)
            person, conf, _, auto = state(d)
            thr = get_settings(d)["threshold"]
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")], np.int64)
            mi = np.nonzero(np.isin(person, named))[0]
            if not len(mi):
                return []
            fit = person_fit(fd["E"][mi], person[mi], conf[mi], auto[mi], thr)[1]
            un = conf[mi] == 0
            q, f = mi[un], fit[un]
            o = np.argsort(f, kind="stable")
            return list(zip(f[o].tolist(), fd["ids"][q[o]].tolist(), person[q[o]].tolist()))
        return memo("check_queue", make)

    @app.post("/api/check")
    def api_check():
        """The next guesses to check: {total: how many are left (not counting `skip`), items}."""
        d, b = db(), body()
        skip = {int(x) for x in b.get("skip", []) if str(x).isdigit()}
        who = b.get("person")
        q = [x for x in check_queue(d) if x[1] not in skip and (not who or x[2] == int(who))]
        if b.get("sure"):  # the surest first
            q = q[::-1]
        items = q[:max(1, min(int(b.get("n", 20)), 50))]
        rows = {r["id"]: r for r in _in(d, "SELECT id, photo_id, x1, y1, x2, y2, person_id FROM faces WHERE id IN (?)", [f for _, f, _ in items])} if items else {}
        pids = sorted({p for _, _, p in items})
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", pids)} if pids else {}
        refs = {}
        for p in pids:  # what they look like: their clearest confirmed faces
            refs[p] = [r[0] for r in d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY pinned DESC, IFNULL(turn,9)<?, "
                                                "score*MIN(px,160) DESC LIMIT 5", (p, SIDE_TURN))]
        out = []
        for fit, fid, p in items:
            r = rows.get(fid)
            if not r or r["person_id"] != p:
                continue
            out.append({"fid": fid, "photo": r["photo_id"], "box": [r["x1"], r["y1"], r["x2"], r["y2"]], "pid": p,
                        "name": names.get(p, ""), "fit": round(fit, 3), "refs": [x for x in refs[p] if x != fid][:4]})
        return jsonify(total=len(q) - len(items), items=out)  # total: left besides these

    @app.route("/api/check/people")
    def api_check_people():
        """Named people with guesses to check, the most first: [[id, name, count]]."""
        d = db()
        cnt = {}
        for _, _, p in check_queue(d):
            cnt[p] = cnt.get(p, 0) + 1
        names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", list(cnt))} if cnt else {}
        return jsonify(sorted(([p, names.get(p, "?"), n] for p, n in cnt.items()), key=lambda x: -x[2]))

    def named_centres(d):
        """{person id: the average of their confirmed faces} for the people you named (to suggest a name)."""
        def make():
            fd = face_data(d)
            person, conf = state(d)[:2]
            named = [r[0] for r in d.execute("SELECT id FROM persons WHERE name IS NOT NULL AND hidden=0")]
            out = {}
            for p in named:
                m = (person == p) & (conf == 1)
                if m.sum() < 2:
                    m = person == p
                if m.any():
                    c = fd["E"][m].mean(0)
                    out[p] = c / max(np.linalg.norm(c), 1e-9)
            return out
        return memo("named_centres", make)

    def whoto_names(d, ids):
        """What Whoto would call these faces: {face id: (person id, name, kind)}; kind: named (confirmed), guess (in a
        named person, not confirmed) or suggest (no name yet: the named person they look most like, if fairly sure)."""
        rows = _in(d, "SELECT f.id, f.person_id, f.pinned, f.not_person, p.name FROM faces f LEFT JOIN persons p ON p.id=f.person_id "
                      "WHERE f.id IN (?)", ids) if ids else []
        out, need = {}, []
        for r in rows:
            if r["person_id"] and r["name"]:
                out[r["id"]] = (r["person_id"], r["name"], "named" if r["pinned"] else "guess")
            else:
                need.append((r["id"], r["not_person"]))
        if need:
            fd, cen = face_data(d), named_centres(d)
            if cen:
                pids = list(cen)
                C = np.stack([cen[p] for p in pids])
                thr = get_settings(d)["threshold"] + 0.05  # a little stricter than grouping: it's a suggestion
                names = {r[0]: r[1] for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", pids)}
                for fid, notp in need:
                    i = np.searchsorted(fd["ids"], fid)
                    if i >= len(fd["ids"]) or fd["ids"][i] != fid:
                        continue
                    sims = C @ fd["E"][i]
                    for j in np.argsort(-sims)[:2]:
                        if pids[j] != notp and sims[j] >= thr:  # never someone you said it isn't
                            out[fid] = (pids[j], names[pids[j]], "suggest")
                            break
        return out

    @app.post("/api/faces/names")
    def faces_names():
        """For the selection bar: what Accept would do with these faces."""
        d, b = db(), body()
        w = whoto_names(d, [int(i) for i in b.get("ids", [])])
        return jsonify({str(f): {"pid": p, "name": n, "kind": k} for f, (p, n, k) in w.items()})

    @app.post("/api/faces/accept")
    def faces_accept():
        """Accept Whoto's names for these faces: its guesses are confirmed, its suggestions given and confirmed."""
        d, b = db(), body()
        w = {f: v for f, v in whoto_names(d, [int(i) for i in b.get("ids", [])]).items() if v[2] != "named"}
        if not w:
            return jsonify(error="Whoto has no name for these faces. Use Name them… instead.")
        pids = sorted({p for p, _, _ in w.values()})
        snap = snapshot(d, pids, list(w))
        for p in pids:
            d.execute("UPDATE persons SET locked=1 WHERE id=?", (p,))
        d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL, ignored=0 WHERE id=?",
                      [(p, f) for f, (p, _, _) in w.items()])
        who = list(dict.fromkeys(n for _, n, _ in w.values()))
        return done(d, snap, f"Confirmed {nfaces(list(w))}: " + ", ".join(who[:4]) + (" …" if len(who) > 4 else ""))

    @app.post("/api/faces/review")
    def faces_review():
        """Checked in bulk: `yes` are this person (confirmed), `no` aren't (taken off them). One Undo step."""
        d, b = db(), body()
        pid = int(b["person"])
        yes, no = [int(i) for i in b.get("yes", [])], [int(i) for i in b.get("no", [])]
        if not d.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
            return jsonify(error="This person no longer exists. Reload the page.")
        snap = snapshot(d, (pid,), yes + no)
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (pid,))
        d.executemany("UPDATE faces SET pinned=1, auto=0 WHERE id=? AND person_id=?", [(i, pid) for i in yes])
        d.executemany("UPDATE faces SET person_id=NULL, pinned=0, auto=0, not_person=? WHERE id=? AND person_id=?",
                      [(pid, i, pid) for i in no])
        return done(d, snap, f"Confirmed {nfaces(yes)} of {pname(d, pid)}" + (f", took off {nfaces(no)}" if no else ""))

    @app.route("/check")
    def check_page():
        d = db()
        who = request.args.get("person", "")
        who = int(who) if who.isdigit() else None
        wname = d.execute("SELECT name FROM persons WHERE id=?", (who,)).fetchone() if who else None
        only = (f'<p class="muted">Only {escape(wname[0])}’s guesses · <a href="/check">everyone’s</a></p>' if wname and wname[0] else "")
        bulk = request.args.get("mode") == "bulk"
        pq = f"&person={who}" if who else ""
        modes = ('<div class="tabs"><span class="tlbl">Show</span>'
                 f'<a href="/check?mode=one{pq}" class="{"" if bulk else "on"}" title="The least sure first, one face at a time">One at a time</a>'
                 f'<a href="/check?mode=bulk{pq}" class="{"on" if bulk else ""}" title="The surest first, 30 faces of one person at a time">Sure ones, in bulk</a></div>')
        if bulk:
            body = ('<h1>Check guesses</h1>' + modes + '<p class="muted">The guesses Whoto is surest of, 30 faces of one person at a time. '
                    'Click the ones that <b>aren’t</b> them, then confirm the rest.</p>'
                    f'<div id="bkp" class="chips bkpeople"></div><div id="bk"></div><script>bulkInit({json.dumps(who)})</script>')
            return page("Check guesses", body, "todo")
        body = ('<h1>Check guesses</h1>' + modes + '<p class="muted">Whoto’s guesses for the people you named, the least sure first. '
                'Each answer teaches Whoto: confirmed faces make the next group update more accurate.</p>' + only
                + '<div id="ck"></div><p class="muted ckkeys">Keys: <kbd>Y</kbd> yes · <kbd>N</kbd> no · <kbd>S</kbd> someone else · '
                '<kbd>→</kbd> skip · <kbd>Z</kbd> undo</p>'
                f'<script>checkInit({json.dumps(who)})</script>')
        return page("Check guesses", body, "todo")

    @app.route("/api/todo/counts")
    def todo_counts():
        d = db()

        def questions():
            st = state(d)
            gr = _Groups(d, st)
            return gr, find_suggestions(d, gr)
        nq = len(memo("suggest", questions)[1])

        def check():  # unsure faces in each named person (as marked on Review faces)
            fd = face_data(d)
            person, conf, _, auto = state(d)
            thr = get_settings(d)["threshold"]
            named = np.array([r[0] for r in d.execute("SELECT id FROM persons WHERE locked=1 AND hidden=0")], np.int64)
            mi = np.nonzero(np.isin(person, named))[0]
            if not len(mi):
                return []
            fit = person_fit(fd["E"][mi], person[mi], conf[mi], auto[mi], thr)[1]
            bad = mi[(fit < thr) & (conf[mi] == 0)]
            pids, cnt = np.unique(person[bad], return_counts=True)
            names = {r[0]: r[1] for r in _in(d, "SELECT id, COALESCE(name, 'Unnamed group') FROM persons WHERE id IN (?)", pids.tolist())}
            return sorted(([int(p), names.get(int(p), "?"), int(c)] for p, c in zip(pids, cnt)), key=lambda x: -x[2])
        ck = memo("todo_check", check)
        return jsonify(questions=nq, check=sum(c for _, _, c in ck), people=ck[:12])

    # ---- Folders: what's scanned, add folders, scan for new photos (in the background, one at a time)
    JOB = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "folders": []}
    job_lock = threading.Lock()

    def run_scan(roots, full=False):
        con = open_db(db_path)
        try:
            def prog(text, done, total):
                JOB.update(text=text, done=done, total=total)

            def grp(msg):  # the steps of updating groups, on the page
                JOB.update(text=f"Updating groups · {msg}", done=0, total=0)
            if full:
                prog("Saving a backup first …", 0, 0)
                make_backup(db_path, "rescan")
            found, scanned, nf, removed = scan_folders(con, roots, models_dir, progress=prog, stop=lambda: JOB["stop"], full=full)
            if JOB["stop"]:
                if full and scanned:
                    JOB.update(text="Updating groups …", done=0, total=0)
                    recluster(con, progress=grp)
                JOB.update(state="stopped", text=(f"Stopped after {scanned:,} photos ({nf:,} new faces). A full rescan starts "
                                                  "from the beginning again." if full else
                                                  f"Stopped after {scanned:,} new photos ({nf:,} faces). "
                                                  "Scan again to carry on where it stopped."))
                return
            if full:
                JOB.update(text=f"Updating groups ({nf:,} new faces) …", done=0, total=0)
                recluster(con, progress=grp)
                JOB.update(state="done", text=f"Full rescan done: {scanned:,} photos read again, {nf:,} new faces"
                                              + (f", {removed:,} gone from disk" if removed else "") + ".")
                places_start()
                return
            if scanned or removed:
                JOB.update(text=f"Updating groups ({nf:,} new faces) …", done=0, total=0)
                recluster(con, progress=grp)
            JOB.update(state="done", text=(f"Done: {found:,} photos, {scanned:,} new or changed, {nf:,} new faces"
                                           + (f", {removed:,} gone from disk" if removed else "") + "."
                                           if scanned or removed else f"Done: {found:,} photos, nothing new."))
            places_start()
        except Exception as e:  # shown on the page
            JOB.update(state="error", text=f"The scan stopped: {type(e).__name__}: {e}")
        finally:
            con.close()

    @app.post("/api/folders/scan")
    def folders_scan():
        b = body()
        d = db()
        if b.get("path"):
            p = local_path(b["path"])
            if not os.path.isdir(p):
                return jsonify(error=f"Can't find the folder {b['path']}. Check the spelling (for example D:\\Photos).")
            roots = [p]
        else:
            roots = [p for p in (b.get("folders") or list(scan_roots(d))) if os.path.isdir(p)]
            if not roots:
                return jsonify(error="None of these folders can be found. Is the drive connected?")
        full = bool(b.get("full"))
        if full and int(b.get("expect", -1)) != d.execute("SELECT COUNT(*) FROM photos").fetchone()[0]:
            return jsonify(error="The library changed since the page loaded. Reload the page.")
        with job_lock:
            if JOB["state"] == "running":
                return jsonify(error="Whoto is busy (scanning or updating groups). Try again when it's done.")
            JOB.update(state="running", text="Starting …", done=0, total=0, stop=False, folders=[shown_path(r) for r in roots])
        threading.Thread(target=run_scan, args=(roots, full), daemon=True).start()
        return jsonify(ok=True)

    @app.post("/api/folders/pick")
    def folders_pick():
        """Show the system's "Choose a folder" window (on this computer: Whoto only listens to 127.0.0.1)."""
        if not can_pick_folder():
            return jsonify(error="Choosing a folder doesn't work here. Type the folder's path instead.")
        try:
            p = pick_folder()
        except Exception as e:
            return jsonify(error=str(e) if isinstance(e, RuntimeError) else f"Couldn't open the folder window: {e}")
        return jsonify(path=p) if p else jsonify(cancel=True)

    @app.route("/api/folders/status")
    def folders_status():
        return jsonify({k: v for k, v in JOB.items() if k != "stop"})

    @app.post("/api/folders/stop")
    def folders_stop():
        JOB["stop"] = True
        return jsonify(ok=True)

    @app.post("/api/folders/remove")
    def folders_remove():
        """Take a folder out of Whoto: its photos and their faces leave the library (the files stay)."""
        d = db()
        b = body()
        roots = scan_roots(d)
        p = b.get("path")
        if p not in roots:
            return jsonify(error="That folder isn't in the list any more. Reload the page.")
        if JOB["state"] == "running":
            return jsonify(error="Wait for the scan to finish first.")
        like = os.path.join(p, "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        n = d.execute("SELECT COUNT(*) FROM photos WHERE path LIKE ? ESCAPE '\\'", (like,)).fetchone()[0]
        if n != int(b.get("expect", -1)):
            return jsonify(error="The folder changed since the page loaded. Reload the page.")
        try:  # Undo can't bring a folder back: keep a backup from right before
            make_backup(db_path, "folder")
        except Exception as e:
            return jsonify(error=f"Couldn't save a backup first, so nothing was changed: {e}")
        bump_faces_version(d, photos=True)
        d.execute("DELETE FROM photos WHERE path LIKE ? ESCAPE '\\'", (like,))
        del roots[p]
        save_roots(d, roots)
        d.commit()
        return jsonify(ok=True, label=f"Took {shown_path(p)} out of Whoto ({n:,} photos)")

    def finder_html(d):
        cur = get_finder(d)
        n = d.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
        rate = {"standard": 70, "accurate": 40}[cur]  # photos a second, measured on this computer's kind of setup
        mins = max(1, round(n / rate / 60))
        return (f'<div class="fcard finder"><div class="ftitle">Full rescan</div>'
                f'<div class="bar" style="margin:10px 0 0"><button onclick="fullRescan({n},{mins},\'{FINDERS[cur][0]}\')">{ic("scan", 16)}Full rescan…</button>'
                f'<span class="muted">Reads all {n:,} photos again with the face finder <b>{FINDERS[cur][0]}</b> '
                f'(<a href="/settings">Settings</a>; about {mins} minutes). Names are kept. Asks first.</span></div></div>')

    def addf_html():
        """Adding a photo folder: "Choose a folder…" (the system's folder window), or type its path."""
        pick = can_pick_folder()
        return ('<div class="addf">'
                + (f'<button class="pri" onclick="pickFolder(this)">{ic("folder", 16)}Choose a folder…</button>' if pick else "")
                + '<input type="text" id="newfolder" placeholder="'
                + ("Or type its path, for example D:\\Photos" if pick else "Add a folder, for example D:\\Photos")
                + f'" autocomplete="off" spellcheck="false" onkeydown="if(event.key===\'Enter\')addFolder()">'
                f'<button{"" if pick else " class=pri"} onclick="addFolder()">{ic("plus", 16)}Add and scan</button></div>')

    @app.route("/folders")
    def folders():
        d = db()
        roots = scan_roots(d)
        if roots and not d.execute("SELECT 1 FROM meta WHERE k='folders'").fetchone():
            save_roots(d, roots)  # worked out from the photos once; kept from now on
            d.commit()

        def make():  # photos and faces per folder, and per folder just below it
            out = {}
            for path, nf in d.execute("SELECT path, nfaces FROM photos"):
                for r in roots:
                    if path.startswith(os.path.join(r, "")):
                        rest = path[len(r) + 1:]
                        sub = rest.split("/", 1)[0] if "/" in rest else ""
                        o = out.setdefault(r, {"n": 0, "f": 0, "subs": {}})
                        o["n"] += 1
                        o["f"] += nf or 0
                        s = o["subs"].setdefault(sub, [0, 0])
                        s[0] += 1
                        s[1] += nf or 0
                        break
            return out
        stats = memo(("folders", json.dumps(sorted(roots))), make)
        cards = []
        for r, info in sorted(roots.items()):
            st = stats.get(r, {"n": 0, "f": 0, "subs": {}})
            here = os.path.isdir(r)
            subs = sorted(st["subs"].items(), key=lambda kv: (kv[0] == "", kv[0].lower()))
            sub_rows = "".join(
                f'<div class="frow"><span class="fname">{ic("folder", 16)}{escape(s) if s else "<i>Photos directly in this folder</i>"}</span>'
                f'<span class="muted">{c[0]:,} photos · {c[1]:,} faces</span></div>' for s, c in subs)
            cards.append(
                f'<div class="fcard" data-path="{escape(r)}"><div class="fhead"><div class="ficon">{ic("folder", 22)}</div>'
                f'<div class="ftext"><div class="ftitle">{escape(shown_path(r))}</div>'
                f'<div class="muted">{st["n"]:,} photos · {st["f"]:,} faces · '
                + (f'last scanned {escape(info["scanned"])}' if info.get("scanned") else "scanned before Whoto kept track")
                + ("" if here else ' · <b class="warn">can\'t be found right now (drive not connected?)</b>') + '</div></div>'
                f'<div class="fact"><button class="pri" onclick="scanFolders([this.closest(\'.fcard\').dataset.path])" '
                f'title="Look for new, changed and deleted photos in this folder"{" disabled" if not here else ""}>{ic("refresh", 16)}Scan for new photos</button>'
                f'<details class="more"><summary class="btn">{ic("more", 16)}</summary><div class="menu" style="right:0;left:auto">'
                f'<button onclick="revealFolder(this.closest(\'.fcard\').dataset.path)"><b>Show in folder</b><span>Open it in File Explorer.</span></button>'
                f'<hr><button class="mdanger" onclick="removeFolder(this.closest(\'.fcard\').dataset.path,{st["n"]})"><b>Take out of Whoto…</b>'
                f'<span>Its photos and faces leave the library. The files on disk aren\'t touched. Asks first.</span></button>'
                f'</div></details></div></div>'
                + (f'<details class="fsubs"><summary>{len(subs):,} folder{"s" if len(subs) != 1 else ""} inside</summary>{sub_rows}</details>' if subs else "")
                + '</div>')
        body = ('<a class="crumb" href="/settings">← Settings</a><h1>Folders</h1><p class="muted">The folders Whoto looks in for photos. Your photos are only read, '
                'never changed or moved.</p>'
                '<div id="scanjob" class="scanjob" style="display:none"><div class="sjtext"></div><div class="prog"><i></i></div>'
                '<button class="sjstop" onclick="stopScan()">Stop</button></div>'
                + addf_html() +
                f'<div class="flist">{"".join(cards) or "<p class=muted>No folders yet. Add one above.</p>"}</div>'
                + (f'<div class="bar" style="margin-top:14px"><button onclick="scanFolders(null)">{ic("refresh", 16)}Scan all folders</button>'
                   f'<span class="muted">New photos are found and grouped; names and everything you sorted are kept.</span></div>' if len(roots) > 1 else "")
                + finder_html(d)
                + '<p class="muted" style="margin-top:14px">Same photo in several folders? See <a href="/copies">Duplicate photos</a>.</p>'
                + backups_html() + '<script>scanPoll()</script>')
        return page("Folders", body, "folders")

    @app.post("/api/folder/reveal")
    def folder_reveal():
        p = body().get("path", "")
        if p not in scan_roots(db()):
            return jsonify(error="Unknown folder.")
        err = reveal_in_folder(p)
        return jsonify(error=err) if err else jsonify(ok=True)

    # ---- one photo: look again for faces, or add one by hand
    @app.post("/api/photo/<int:phid>/findfaces")
    def photo_findfaces(phid):
        d = db()
        try:
            ids, back, err = find_more_faces(d, phid, models_dir)
        except Exception as e:
            return jsonify(error=f"Couldn't check the photo: {e}")
        if err:
            return jsonify(error=err)
        d.commit()
        n = len(ids)
        was = ("" if not back else " (deleted before, now back)" if back == n else f" ({back} of them deleted before, now back)")
        return jsonify(ok=True, n=n, back=back, label=(f"Found {n} more face{'s' if n != 1 else ''}{was}. Right-click one to name it."
                                            if n else "No more faces found in this photo. You can draw one with Add a face."))

    @app.post("/api/photo/<int:phid>/addface")
    def photo_addface(phid):
        d = db()
        b = body()
        box = [float(x) for x in b.get("box", [])]
        if len(box) != 4:
            return jsonify(error="Drag a box around the face.")
        x1, y1, x2, y2 = min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3])
        pid = person_by_name(d, b["name"]) if b.get("name") else None
        try:
            fid, err = add_face_by_hand(d, phid, [max(0, x1), max(0, y1), min(1, x2), min(1, y2)], models_dir, pid)
        except Exception as e:
            return jsonify(error=f"Couldn't add the face: {e}")
        if err:
            d.rollback()
            return jsonify(error=err)
        d.commit()
        return jsonify(ok=True, id=fid, label=f"Added a face of {b['name']}" if b.get("name") else "Added a face")

    STRANGER_MAX = (3, 5, 10, 25, 0)  # "seen in at most N photos" (0: any number)

    # Someone you know turns up on many days; a stranger at one event (a tour guide, wedding guests) only on that
    # day, however many photos. On this library: 9 of 138 named people were seen on one day only (all with 1-5
    # photos), but 64% of unnamed groups, and 308 of the 949 unnamed groups with more than 10 photos.
    def is_stranger(r, mx):
        return (bool(mx) and r["np"] <= mx) or r.get("nd") == 1

    @app.route("/settings")
    def settings_page():
        every, keep = backup_conf(db_path)
        seg = lambda name, cur, opts: (f'<div class="seg" data-set="{name}">' + "".join(
            f'<button class="{"on" if k == cur else ""}{" notr" if t in ("English", "中文") else ""}" data-v="{k}">{t}</button>'
            for k, t in opts) + '</div>')
        card = lambda icon, title, text, ctl: (f'<div class="fcard"><div class="fhead"><div class="ficon">{ic(icon, 22)}</div>'
                                               f'<div class="ftext"><div class="ftitle">{title}</div><div class="muted">{text}</div></div></div>'
                                               f'<div class="setrow">{ctl}</div></div>')
        bs = list_backups(db_path)
        roots = scan_roots(db())
        nfo = len(roots)
        body = ('<h1>Settings</h1>'
                + card("folder", "Photo folders", (f"Whoto looks for photos in {nfo:,} folder{'s' if nfo != 1 else ''}: "
                                                   + ", ".join(escape(shown_path(r)) for r in list(roots)[:3]) + (" …" if nfo > 3 else "") + "."
                                                   if nfo else "No folders yet."),
                       f'<a class="btn pri" href="/folders">{ic("folder", 16)}Folders and scanning</a>')
                + card("people", "Language", "The language of Whoto’s pages. Place names, file names and camera details stay as they are.",
                       seg("lang", lang(), (("en", "English"), ("zh", "中文"))))
                + card("eye", "Appearance", "Light or dark pages. Same as system follows your computer’s setting.",
                       seg("theme", theme(), (("light", "Light"), ("dark", "Dark"), ("auto", "Same as system"))))
                + card("scan", "Face finder", "Finds the faces in your photos (who they are is worked out the same way with either). "
                       "New photos are scanned with it; a Full rescan on Folders reads the photos you have again.",
                       seg("finder", get_finder(db()), [(k, v[0]) for k, v in FINDERS.items()])
                       + '<div class="setopts">' + "".join(f'<div><b>{t}</b> <span class="muted">{escape(tip)}</span></div>' for t, tip in FINDERS.values())
                       + '</div>')
                + card("scan", "New photos", "Whoto can look in your folders for new photos by itself: a minute after it starts, "
                       "then once a day. Their faces are sorted at the next Update groups.",
                       seg("autoscan", "off" if (db().execute("SELECT v FROM meta WHERE k='autoscan'").fetchone() or [""])[0] == "off" else "on",
                           (("on", "Look every day"), ("off", "Only when I press Scan"))))
                + card("map", "Map", "The map on Places and on each photo’s page.",
                       seg("map", "offline" if map_offline(db()) else "online", (("online", "Online (OpenStreetMap)"), ("offline", "Offline only")))
                       + '<div class="setopts"><div><b>Online</b> <span class="muted">Detailed map pictures from OpenStreetMap over the internet. '
                         'Your photos and their locations stay on this computer, but the map server sees which part of the map you look at.</span></div>'
                         '<div><b>Offline only</b> <span class="muted">A plainer map (countries, regions, towns) drawn on this computer. '
                         'Nothing goes over the internet.</span></div></div>')
                + card("shield", "Backups", "A copy of the library (names, confirmations, everything you sorted; not your photos). "
                       "A backup is also saved before big steps: taking a folder out, leaving out copies, deleting faces of groups, updating groups."
                       + (f' Each one is about {bs[0]["size"] / 1e9:.1f} GB.' if bs else ""),
                       '<div class="setl"><span class="tlbl">How often</span>'
                       + seg("backup_every", every, [(k, v[0]) for k, v in BACKUP_EVERY.items()]) + '</div>'
                       '<div class="setl"><span class="tlbl">Keep</span>'
                       + seg("backup_keep", str(keep), [(str(k), f"Newest {k}") for k in BACKUP_KEEPS]) + '</div>'
                       '<p class="muted setnote">Backups you make with Back up now are always kept. Keeping fewer removes '
                       'the older ones at the next backup. <a href="/folders">See the backups</a></p>'))
        return page("Settings", body, "settings")

    @app.post("/api/autoscan/seen")
    def autoscan_seen():
        d = db()
        d.execute("DELETE FROM meta WHERE k='autoscan_new'")
        d.commit()
        return jsonify(ok=True)

    @app.post("/api/settings")
    def api_settings():
        b, d = body(), db()
        if b.get("autoscan") in ("on", "off"):
            d.execute("INSERT OR REPLACE INTO meta VALUES('autoscan', ?)", (b["autoscan"],))
        if "finder" in b:
            if b["finder"] not in FINDERS:
                return jsonify(error="Unknown face finder.")
            if JOB["state"] == "running":
                return jsonify(error="Wait for the scan to finish first.")
            d.execute("INSERT OR REPLACE INTO meta VALUES('finder', ?)", (b["finder"],))
        if b.get("map") in ("online", "offline"):
            d.execute("INSERT OR REPLACE INTO meta VALUES('map', ?)", (b["map"],))
        if b.get("backup_every") in BACKUP_EVERY:
            d.execute("INSERT OR REPLACE INTO meta VALUES('backup_every', ?)", (b["backup_every"],))
        if str(b.get("backup_keep", "")).isdigit() and int(b["backup_keep"]) in BACKUP_KEEPS:
            d.execute("INSERT OR REPLACE INTO meta VALUES('backup_keep', ?)", (str(int(b["backup_keep"])),))
        d.commit()
        return jsonify(ok=True, label="Saved")

    @app.route("/strangers")
    def strangers():
        """Clean up strangers: unnamed groups, fewest photos first, to hide or delete many at once."""
        d = db()
        try:
            mx = int(request.args.get("max", 10))
        except ValueError:
            mx = 10
        mx = mx if mx in STRANGER_MAX else 10
        most = request.args.get("sort") == "most"
        pg, per = pg_arg(), per_arg("groups")
        fd = face_data(d)
        person = state(d)[0]

        def make():
            m = person >= 0
            ids, cnt = np.unique(person[m], return_counts=True)
            return dict(zip(ids.tolist(), cnt.tolist()))
        nf = memo("nfaces_by_person", make)
        oneday = request.args.get("days") == "1"
        naming = not mx and most  # To do's "Groups to name": the big unnamed groups seen on more than one day
        groups = [r for r in memo("people", lambda: people_summary(d)) if not r["name"] and not r["hidden"]
                  and (r.get("nd") == 1 if oneday else not is_stranger(r, 10) if naming else (not mx or is_stranger(r, mx)))]
        groups.sort(key=lambda r: (-r["np"], r["id"]) if most else (r["np"], r["id"]))
        total, tfaces = len(groups), sum(nf.get(r["id"], 0) for r in groups)
        rows = groups[(pg - 1) * per: pg * per]
        # up to 4 of each group's clearest faces
        want = np.array([r["id"] for r in rows], np.int64)
        idx = np.nonzero(np.isin(person, want))[0]
        q = fd["score"][idx] * np.minimum(fd["px"][idx], 160)
        idx = idx[np.lexsort((-q, side_faces(d, fd["ids"][idx]), person[idx]))]  # side-on faces last
        samples = {}
        for i in idx.tolist():
            s = samples.setdefault(int(person[i]), [])
            if len(s) < 4:
                s.append(int(fd["ids"][i]))
        dq = "&days=1" if oneday else ""
        base = f"/strangers?max={mx}" + ("&sort=most" if most else "") + dq
        lim = lambda n: f"/strangers?max={n}" + ("&sort=most" if most else "")
        filt = ('<div class="tabs sortsw"><span class="tlbl">Seen in</span>'
                + "".join(f'<a href="{lim(n)}" class="{"on" if n == mx and not oneday else ""}">{f"≤ {n} photos" if n else "Any number"}</a>'
                          for n in STRANGER_MAX)
                + '<a href="/strangers?max=0&days=1' + ("&sort=most" if most else "") + f'" class="{"on" if oneday else ""}" '
                f'title="Groups seen on one day only, however many photos: usually people at one event">One day only</a>'
                + f'<span class="tlbl" style="margin-left:18px">Sort</span>'
                f'<a href="/strangers?max={mx}{dq}" class="{"" if most else "on"}">Fewest photos first</a>'
                f'<a href="/strangers?max={mx}&sort=most{dq}" class="{"on" if most else ""}">Most photos first</a></div>')
        cards = []
        for r in rows:
            n = nf.get(r["id"], 0)
            imgs = "".join(f'<img loading="lazy" src="/face/{f}.jpg" alt="">' for f in samples.get(r["id"], []))
            cards.append(f'<div class="gcard scard" data-gid="{r["id"]}" data-nf="{n}" onclick="gtog(this,event)">'
                         f'<div class="qfaces">{imgs}</div><div class="c"><span>{r["np"]:,} photo{"s" if r["np"] != 1 else ""}'
                         + (' <span class="tag" title="All on the same day: usually someone at one event">one day</span>' if r.get("nd") == 1 and r["np"] > 1 else "")
                         + f'</span>'
                         f'<a href="/p/{r["id"]}" target="_blank" title="Open this group in a new tab (to name it, for example)" '
                         f'onclick="event.stopPropagation()">open ↗</a></div></div>')
        if rows:
            every = json.dumps([r["id"] for r in groups])  # the whole list, all pages: "Hide all"
            listing = ('<div class="bar sticky"><button onclick="gall(\'.gcard\')">Select page <kbd class="kb">A</kbd></button>'
                       '<button data-needg disabled onclick="gall(null)">Clear <kbd class="kb">C</kbd></button>'
                       '<span id="gselc" class="selc"></span><span class="selhint muted">Click groups to select them (shift-click: a range)</span>'
                       '<button data-needg disabled class="pri" onclick="hideGroups()" title="Keep them out of People; new photos of them stay hidden too">Hide selected <kbd class="kb">H</kbd></button>'
                       '<button data-needg disabled class="danger" onclick="delGroups()" title="Delete every face of the selected groups from Whoto (asks first)">Delete their faces… <kbd class="kb">D</kbd></button>'
                       + ("" if naming or total <= len(rows) else
                          f'<button onclick="hideAll(this)" data-ids="{escape(every)}" data-nf="{tfaces}" '
                          f'title="Hide every group in this list, on all {-(-total // per):,} pages (asks first; Undo takes it back)">'
                          f'Hide all {total:,} in this list…</button>')
                       + f'{per_select("groups", per, total)}</div>'
                       f'<div class="ggrid sgrid">{"".join(cards)}</div>' + pager(pg, total, per, base, "groups")
                       + '<script>todoKeys({a:()=>gall(".gcard"),c:()=>gall(null),h:hideGroups,d:delGroups})</script>')
        else:
            listing = '<p class="muted">No unnamed groups here. 🎉</p>'
        body = (f'<h1>{"Groups to name" if naming else "Clean up strangers"}</h1>'
                f'<div class="stats"><span><b>{total:,}</b> unnamed group{"s" if total != 1 else ""} · {tfaces:,} faces</span></div>'
                '<details class="help"><summary>How this works</summary><p>These are groups you haven\'t named, smallest first: '
                'mostly people in the background of your photos. Groups seen on <b>one day only</b> are here too, however many '
                'photos: usually people at one event (a tour, a wedding). Click the groups you don\'t know (shift-click selects a range), '
                'then <b>Hide selected</b> to keep them out of People, or <b>Delete their faces…</b> to remove the faces from '
                'Whoto for good (rescans don\'t bring them back; your photos aren\'t touched). Someone you know? Click '
                '<b>open ↗</b> and give them a name. ↶ Undo takes back the last step.</p></details>'
                + filt + listing)
        return page("Clean up strangers", body, "strangers")

    @app.post("/api/photo/<int:phid>/reveal")
    def reveal(phid):
        r = db().execute("SELECT path FROM photos WHERE id=?", (phid,)).fetchone()
        if not r:
            abort(404)
        err = reveal_in_folder(r["path"])
        return jsonify(error=err) if err else jsonify(ok=True)

    def _photo_row(phid):
        r = db().execute("SELECT path, mtime, size FROM photos WHERE id=?", (phid,)).fetchone()
        if not r or not os.path.exists(r["path"]):
            abort(404)
        return r

    def _jpeg(path, side):
        im, _ = open_rgb(path, side)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        return buf.getvalue()

    # Image URLs only carry a photo/face number, and numbers are reused when a library is rebuilt or another
    # library is opened. So the browser must check back each time (ETag -> a cheap "304 not changed")
    # instead of trusting a cached copy, which could show a different photo than the one that opens.
    def _tag(*parts):
        return "-".join(str(x) for x in (lib_tag, *parts))

    def _cached(tag, make):
        if request.if_none_match.contains(tag):
            r = Response(status=304)
        else:
            try:
                r = Response(make(), mimetype="image/jpeg")
            except Exception:
                abort(404)
        r.set_etag(tag)
        r.headers["Cache-Control"] = "no-cache"
        return r

    I18N_SCRIPT = {}

    @app.route("/i18n/zh.js")
    def i18n_js():
        if "js" not in I18N_SCRIPT:
            I18N_SCRIPT["js"] = "const I18N_D=" + json.dumps(I18N_ZH, ensure_ascii=False) + ";\n" + I18N_JS
        return Response(I18N_SCRIPT["js"], mimetype="application/javascript",
                        headers={"Cache-Control": "max-age=31536000, immutable"})

    I18N_V = hashlib.md5((json.dumps(I18N_ZH, sort_keys=True) + I18N_JS).encode()).hexdigest()[:10]

    def lang():
        return "zh" if request.cookies.get("lang") == "zh" else "en"

    def theme():
        t = request.cookies.get("theme")
        return t if t in ("light", "dark") else "auto"

    CSS_T = {"auto": CSS + ":root{color-scheme:light dark}",
             "dark": CSS.replace("@media (prefers-color-scheme:dark)", "@media all") + ":root{color-scheme:dark}",
             "light": CSS.replace("@media (prefers-color-scheme:dark)", "@media not all") + ":root{color-scheme:light}"}

    @app.route("/thumb/<int:phid>.jpg")
    def thumb(phid):
        r = _photo_row(phid)
        # named after the file itself (path, time, size), not the photo number, which another library reuses
        key = hashlib.sha1(f"{wsl_form(r['path'])}|{int(r['mtime'])}|{r['size']}".encode()).hexdigest()[:24]
        f = cache / f"{key}.jpg"
        def make():
            if not f.exists():
                f.write_bytes(_jpeg(r["path"], 400))
            return f.read_bytes()
        return _cached(_tag("t", phid, int(r["mtime"]), r["size"]), make)

    from collections import OrderedDict
    recent, rlock = OrderedDict(), threading.Lock()  # the last viewer photos, so going back is instant

    @app.route("/img/<int:phid>.jpg")
    def img(phid):
        """The photo for the viewer; ?full=1: at full size, for zooming in."""
        r = _photo_row(phid)
        full = request.args.get("full") == "1"
        tag = _tag("I" if full else "i", phid, int(r["mtime"]), r["size"])

        def make():
            with rlock:
                if tag in recent:
                    recent.move_to_end(tag)
                    return recent[tag]
            data = _jpeg(r["path"], 8000 if full else 1800)
            with rlock:
                recent[tag] = data
                while len(recent) > 30 or sum(len(v) for v in recent.values()) > 120_000_000:
                    recent.popitem(last=False)
            return data
        return _cached(tag, make)

    @app.route("/api/photo/<int:phid>")
    def photo_info(phid):
        """For the photo viewer: date, file and the people in the photo."""
        d = db()
        ph = d.execute("SELECT path, taken FROM photos WHERE id=?", (phid,)).fetchone()
        if not ph:
            abort(404)
        faces = [{"id": f["id"], "x1": f["x1"], "y1": f["y1"], "x2": f["x2"], "y2": f["y2"], "pid": f["person_id"],
                  "name": f["name"] or ("Unnamed" if f["person_id"] else None), "conf": f["pinned"]}
                 for f in d.execute("SELECT f.id, f.x1, f.y1, f.x2, f.y2, f.person_id, f.pinned, p.name FROM faces f "
                                    "LEFT JOIN persons p ON p.id=f.person_id WHERE photo_id=?", (phid,))]
        pl = d.execute("SELECT place FROM photo_gps WHERE photo_id=?", (phid,)).fetchone()
        return jsonify(path=ph["path"], file=os.path.basename(ph["path"]), taken=ph["taken"], faces=faces,
                       place=pl[0] if pl else None)

    @app.route("/face/<int:fid>.jpg")
    def face(fid):
        r = db().execute("SELECT photo_id, x1, y1 FROM faces WHERE id=?", (fid,)).fetchone()
        if not r:
            abort(404)
        def make():
            t = db().execute("SELECT thumb FROM face_blobs WHERE id=?", (fid,)).fetchone()
            t = t and t["thumb"]
            if not t:
                raise ValueError("no thumbnail")
            return t
        return _cached(_tag("f", fid, r["photo_id"], round(r["x1"], 4), round(r["y1"], 4)), make)

    # ---- actions
    def body():
        return request.get_json(force=True, silent=True) or {}

    # ---- undo: each action saves what it is about to change (the people it touches, their
    # faces and answers, and any other faces it touches); Undo puts that back.
    def _in(d, q, vals):
        vals = list(vals)
        for s in range(0, len(vals), 400):
            ch = vals[s:s + 400]
            yield from d.execute(q.replace("(?)", "(" + ",".join("?" * len(ch)) + ")"), ch)

    def snapshot(d, persons=(), faces=(), with_faces=True):
        ps = sorted({int(p) for p in persons if p is not None})
        fr = {}
        for q, vals in ((("person_id IN (?)", ps), ("not_person IN (?)", ps)) if with_faces else ()) + (("id IN (?)", {int(f) for f in faces}),):
            for r in _in(d, "SELECT id, person_id, pinned, not_person, auto FROM faces WHERE " + q, vals):
                fr[r[0]] = list(r)
        ns = {tuple(r) for r in _in(d, "SELECT a, b FROM not_same WHERE a IN (?)", ps)}
        ns |= {tuple(r) for r in _in(d, "SELECT a, b FROM not_same WHERE b IN (?)", ps)}
        return {"touched": ps,
                "persons": [list(r) for r in _in(d, "SELECT id, name, locked, hidden FROM persons WHERE id IN (?)", ps)],
                "faces": list(fr.values()), "not_same": sorted(ns),
                "relations": sorted({tuple(r) for q in ("a", "b") for r in _in(d, f"SELECT a, b, base FROM relations WHERE {q} IN (?)", ps)}),
                "relation_no": sorted({tuple(r) for q in ("a", "b") for r in _in(d, f"SELECT a, b, base FROM relation_no WHERE {q} IN (?)", ps)}),
                "max_pid": d.execute("SELECT IFNULL(MAX(id), 0) FROM persons").fetchone()[0]}

    def done(d, snap, label, **resp):
        """Save the undo step and commit the action."""
        snap["created"] = [r[0] for r in d.execute("SELECT id FROM persons WHERE id>?", (snap["max_pid"],))]
        d.execute("INSERT INTO undo(time, label, data) VALUES(?,?,?)",
                  (time.strftime("%Y-%m-%d %H:%M"), label, json.dumps(snap)))
        d.execute("DELETE FROM undo WHERE id <= (SELECT MAX(id) FROM undo) - 50")  # keep the last 50
        d.commit()
        return jsonify(ok=True, label=label, **resp)

    def pname(d, pid):
        r = d.execute("SELECT name FROM persons WHERE id=?", (pid,)).fetchone()
        return (r and r["name"]) or "a group"

    def nfaces(ids):
        return f"{len(ids)} face{'s' if len(ids) != 1 else ''}"

    @app.post("/api/undo")
    def undo():
        d = db()
        r = d.execute("SELECT id, label, data FROM undo ORDER BY id DESC LIMIT 1").fetchone()
        if not r:
            return jsonify(error="Nothing to undo.")
        s = json.loads(r["data"])
        touched = set(s["touched"])
        created = [p for p in s["created"] if p not in touched]
        for pid, name, locked, hidden in s["persons"]:
            if d.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
                d.execute("UPDATE persons SET name=?, locked=?, hidden=? WHERE id=?", (name, locked, hidden, pid))
            else:
                d.execute("INSERT INTO persons(id, name, locked, hidden) VALUES(?,?,?,?)", (pid, name, locked, hidden))
        pc = s.get("photo_cols")
        for row in s.get("photos", []):  # photos left out as copies come back (their faces below)
            d.execute(f"INSERT OR IGNORE INTO photos({','.join(pc)}) VALUES({','.join('?' * len(pc))})", row)
            d.execute("DELETE FROM left_out WHERE path=?", (row[pc.index("path")],))
        if s.get("photos"):
            bump_faces_version(d, photos=True)
            COPIES["key"] = None  # look for copies again
        for f in s.get("deleted", []):  # deleted faces come back, with their thumbnails
            row = f["row"]
            if row[8] is not None and not d.execute("SELECT 1 FROM persons WHERE id=?", (row[8],)).fetchone():
                row[8] = None
            fcols = FACES_COLS_ALL if len(row) == len(FACES_COLS_ALL.split(",")) else FACES_COLS
            d.execute(f"INSERT OR REPLACE INTO faces({fcols}) VALUES({','.join('?' * len(row))})", row)
            d.execute("INSERT OR REPLACE INTO face_blobs(id, emb, thumb) VALUES(?,?,?)",
                      (row[0], base64.b64decode(f["emb"]), base64.b64decode(f["thumb"]) if f["thumb"] else None))
            d.execute("DELETE FROM removed_faces WHERE id=?", (row[0],))
            d.execute("UPDATE photos SET nfaces=nfaces+1 WHERE id=?", (row[1],))
        if s.get("deleted"):
            bump_faces_version(d)
        d.executemany("UPDATE faces SET person_id=NULL WHERE person_id=?", [(p,) for p in created])
        d.executemany("UPDATE faces SET person_id=?, pinned=?, not_person=?, auto=? WHERE id=?",
                      [(p, pin, notp, au, fid) for fid, p, pin, notp, au in s["faces"]])
        d.executemany("UPDATE faces SET ignored=? WHERE id=?", [(v, fid) for fid, v in s.get("ignored", [])])
        d.executemany("UPDATE faces SET not_person=NULL WHERE not_person=?", [(p,) for p in created])
        d.executemany("DELETE FROM persons WHERE id=?", [(p,) for p in created])
        both = list(touched) + created
        d.executemany("DELETE FROM not_same WHERE a=? OR b=?", [(p, p) for p in both])
        d.executemany("INSERT OR IGNORE INTO not_same SELECT ?, ? WHERE EXISTS (SELECT 1 FROM persons WHERE id=?) "
                      "AND EXISTS (SELECT 1 FROM persons WHERE id=?)", [(a, b, a, b) for a, b in s["not_same"]])
        if "relations" in s:  # undo steps saved before relations existed leave them alone
            for t in ("relations", "relation_no"):
                d.executemany(f"DELETE FROM {t} WHERE a=? OR b=?", [(p, p) for p in both])
                d.executemany(f"INSERT OR IGNORE INTO {t} SELECT ?, ?, ? WHERE EXISTS (SELECT 1 FROM persons WHERE id=?) "
                              "AND EXISTS (SELECT 1 FROM persons WHERE id=?)", [(a, b, base, a, b) for a, b, base in s[t]])
        d.execute("DELETE FROM undo WHERE id=?", (r["id"],))
        d.commit()
        nxt = d.execute("SELECT label FROM undo ORDER BY id DESC LIMIT 1").fetchone()  # what Undo would take back now
        return jsonify(ok=True, msg=f"Undone: {r['label']}", next=nxt[0] if nxt else None)

    def merge_into(d, src, dst, strays=True):
        if src == dst:
            return
        if strays:
            merge_strays(d, [src], dst)
        d.execute("UPDATE faces SET person_id=?, not_person=NULL WHERE person_id=?", (dst, src))
        d.execute("UPDATE faces SET not_person=? WHERE not_person=?", (dst, src))
        # "src is not X" now means "dst is not X"
        for r in d.execute("SELECT a, b FROM not_same WHERE a=? OR b=?", (src, src)).fetchall():
            o = r["b"] if r["a"] == src else r["a"]
            if o != dst:
                d.execute("INSERT OR IGNORE INTO not_same VALUES(?,?)", (min(o, dst), max(o, dst)))
        for r in d.execute("SELECT a, b, base FROM relations WHERE a=? OR b=?", (src, src)).fetchall():  # relations move too
            a, b = (dst if r["a"] == src else r["a"]), (dst if r["b"] == src else r["b"])
            if a != b:
                if r["base"] not in REL_GEN:
                    a, b = min(a, b), max(a, b)
                d.execute("INSERT OR IGNORE INTO relations VALUES(?,?,?)", (a, b, r["base"]))
        d.execute("DELETE FROM persons WHERE id=?", (src,))  # its not_same and relations rows go with it

    @app.post("/api/suggest/answer")
    def suggest_answer():
        d = db()
        b = body()
        a, t = int(b["a"]), int(b["b"])
        rows = {r["id"]: r for r in d.execute(
            "SELECT p.id, p.name, (SELECT COUNT(*) FROM faces WHERE person_id=p.id) n FROM persons p WHERE id IN (?,?)", (a, t))}
        if len(rows) < 2 or a == t:
            return jsonify(error="These groups changed since the page loaded. Reload the page.")
        snap = snapshot(d, (a, t))
        if b.get("same"):
            if rows[a]["name"] and not rows[t]["name"]:
                a, t = t, a
            elif not rows[a]["name"] and not rows[t]["name"] and rows[a]["n"] > rows[t]["n"]:
                a, t = t, a
            merge_into(d, a, t)
            d.execute("UPDATE persons SET locked=1 WHERE id=?", (t,))
            return done(d, snap, f"Same person: merged into {pname(d, t)}")
        # answering confirms both groups, so they keep their faces through a re-group
        d.execute("UPDATE persons SET locked=1 WHERE id IN (?,?)", (a, t))
        d.execute("INSERT OR IGNORE INTO not_same VALUES(?,?)", (min(a, t), max(a, t)))
        return done(d, snap, "Different people")

    @app.post("/api/suggest/batch")
    def suggest_batch():
        """Answer for one person at once: groups `yes` are them (merged in), groups `no` aren't."""
        d = db()
        b = body()
        t = int(b["target"])
        yes, no = [int(x) for x in b.get("yes", [])], [int(x) for x in b.get("no", [])]
        allg = [t] + yes + no
        rows = {r["id"]: r for r in _in(d, "SELECT id, name FROM persons WHERE id IN (?)", allg)}
        if len(set(allg)) != len(allg) or any(x not in rows for x in allg) or any(rows[y]["name"] for y in yes):
            return jsonify(error="These groups changed since the page loaded. Reload the page.")
        snap = snapshot(d, allg)
        merge_strays(d, yes, t)
        for y in yes:
            merge_into(d, y, t, strays=False)
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (t,))
        for n in no:  # like answering No: both groups are kept, and never asked about again
            d.execute("UPDATE persons SET locked=1 WHERE id=?", (n,))
            d.execute("INSERT OR IGNORE INTO not_same VALUES(?,?)", (min(n, t), max(n, t)))
        who = rows[t]["name"] or "this group"
        label = f"{who}: {len(yes)} group{'s' if len(yes) != 1 else ''} merged in, {len(no)} not {who}"
        return done(d, snap, label, msg=label)

    @app.post("/api/person/<int:pid>/rename")
    def rename(pid):
        d = db()
        name = (body().get("name") or "").strip()
        old = pname(d, pid)
        if not name:
            snap = snapshot(d, (pid,))
            d.execute("UPDATE persons SET name=NULL WHERE id=?", (pid,))
            return done(d, snap, f"Removed the name {old}")
        other = person_by_name(d, name, create=False)
        snap = snapshot(d, (pid, other))
        if other and other != pid:  # same name as an existing person -> they're the same person
            merge_into(d, pid, other)
            return done(d, snap, f"Merged {old} into {name}", go=f"/p/{other}")
        d.execute("UPDATE persons SET name=?, locked=1 WHERE id=?", (name, pid))
        return done(d, snap, f"Named {old} {name}")

    @app.post("/api/person/<int:pid>/merge")
    def merge(pid):
        d = db()
        name = body()["name"]
        snap = snapshot(d, (pid, person_by_name(d, name, create=False)))
        old = pname(d, pid)
        dst = person_by_name(d, name)
        merge_into(d, pid, dst)
        return done(d, snap, f"Merged {old} into {name}", go=f"/p/{dst}")

    @app.post("/api/person/<int:pid>/cover")
    def new_cover(pid):
        """Use this face as the group's picture."""
        d = db()
        fid = int(body().get("face", -1))
        if not d.execute("SELECT 1 FROM faces WHERE id=? AND person_id=?", (fid, pid)).fetchone():
            return jsonify(error="That face isn't in this group any more. Reload the page.")
        d.execute("UPDATE persons SET cover=? WHERE id=?", (fid, pid))
        d.commit()
        return jsonify(ok=True, cover=fid, label=f"Changed the picture of {pname(d, pid)}")

    @app.route("/api/person/<int:pid>/faces")
    def cover_choices(pid):
        """Faces to pick the group's picture from: confirmed and clearest first, a page at a time."""
        d = db()
        n, off = min(int(request.args.get("n", 24)), 100), max(int(request.args.get("offset", 0)), 0)
        ids = [r[0] for r in d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY IFNULL(turn,9)<?, pinned DESC, "
                                       "score*MIN(px,160) DESC, id LIMIT ? OFFSET ?", (pid, SIDE_TURN, n, off))]
        total = d.execute("SELECT COUNT(*) FROM faces WHERE person_id=?", (pid,)).fetchone()[0]
        cur = chosen_covers(d).get(pid)
        return jsonify(ids=ids, total=total, name=pname(d, pid), current=cur)

    @app.post("/api/person/<int:pid>/hide")
    def hide(pid):
        d = db()
        h = int(body().get("hidden", 1))
        snap = snapshot(d, (pid,))
        d.execute("UPDATE persons SET hidden=?, locked=1 WHERE id=?", (h, pid))
        return done(d, snap, f"{'Hid' if h else 'Unhid'} {pname(d, pid)}")

    @app.post("/api/persons/hide")
    def hide_many():
        """Clean up strangers: hide several groups at once."""
        d = db()
        ids = sorted({int(i) for i in body().get("ids", [])})
        ids = [r[0] for r in _in(d, "SELECT id FROM persons WHERE id IN (?)", ids)]
        if not ids:
            return jsonify(error="These groups are gone. Reload the page.")
        snap = snapshot(d, ids)
        d.executemany("UPDATE persons SET hidden=1, locked=1 WHERE id=?", [(i,) for i in ids])
        return done(d, snap, f"Hid {len(ids):,} group{'s' if len(ids) != 1 else ''}")

    @app.post("/api/person/<int:pid>/dissolve")
    def dissolve(pid):
        d = db()
        snap = snapshot(d, (pid,))
        label = f"Broke up {pname(d, pid)}"
        d.execute("UPDATE faces SET person_id=NULL, pinned=0, auto=0 WHERE person_id=?", (pid,))
        d.execute("UPDATE faces SET not_person=NULL WHERE not_person=?", (pid,))
        d.execute("DELETE FROM persons WHERE id=?", (pid,))
        return done(d, snap, label)

    @app.post("/api/faces/remove")
    def remove():
        d = db()
        b = body()
        pid = int(b["person"])
        snap = snapshot(d, (pid,), b["ids"])
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (pid,))  # removing faces = confirming the rest
        d.executemany("UPDATE faces SET person_id=NULL, pinned=0, auto=0, not_person=? WHERE id=? AND person_id=?",
                      [(pid, int(i), pid) for i in b["ids"]])
        return done(d, snap, f"Removed {nfaces(b['ids'])} from {pname(d, pid)}")

    @app.post("/api/person/<int:pid>/fav")
    def person_fav(pid):
        """★: a favourite is shown first on the People page."""
        d = db()
        if not d.execute("SELECT 1 FROM persons WHERE id=? AND name IS NOT NULL", (pid,)).fetchone():
            return jsonify(error="Give this group a name first.")
        d.execute("UPDATE persons SET fav=? WHERE id=?", (1 if body().get("fav") else 0, pid))
        d.commit()
        return jsonify(ok=True)

    @app.post("/api/faces/assign")
    def assign():
        d = db()
        b = body()
        snap = snapshot(d, (person_by_name(d, b["name"], create=False),), b["ids"])
        dst = person_by_name(d, b["name"])
        d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL, ignored=0 WHERE id=?", [(dst, int(i)) for i in b["ids"]])
        return done(d, snap, f"Moved {nfaces(b['ids'])} to {b['name']}")

    @app.post("/api/faces/confirm")
    def confirm():
        """These faces are this person (add=1: also move them here)."""
        d = db()
        b = body()
        pid = int(b["person"])
        if not d.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone():
            return jsonify(error="This person no longer exists. Reload the page.")
        snap = snapshot(d, (pid,), b["ids"])
        d.execute("UPDATE persons SET locked=1 WHERE id=?", (pid,))
        if b.get("add"):
            d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL, ignored=0 WHERE id=?",
                          [(pid, int(i)) for i in b["ids"]])
            return done(d, snap, f"Added {nfaces(b['ids'])} to {pname(d, pid)}")
        d.executemany("UPDATE faces SET pinned=1, auto=0 WHERE id=? AND person_id=?", [(int(i), pid) for i in b["ids"]])
        return done(d, snap, f"Confirmed {nfaces(b['ids'])} of {pname(d, pid)}")

    @app.post("/api/faces/delete")
    def delete_faces():
        """These aren't faces, or are wrong: remove them from the library for good (they aren't
        used for grouping, and rescanning the photo doesn't bring them back). Undo restores them."""
        d = db()
        b = body()
        ids = [int(i) for i in b.get("ids", [])]
        keep = {int(i) for i in b.get("keep", [])}
        kept = 0
        whole = b.get("persons") or ([b["person"]] if b.get("person") is not None else None)
        if whole is not None:  # every face of these groups (strangers): asked for with a typed confirmation
            whole = sorted({int(p) for p in whole})
            ids = [r[0] for r in _in(d, "SELECT id FROM faces WHERE person_id IN (?)", whole)]
            if len(ids) != int(b.get("expect", -1)):
                return jsonify(error="These faces changed since the page loaded. Reload the page and try again.")
            # no backup here: copying a 1 GB library took minutes for every delete; Undo brings the faces back
        if b.get("photo") is not None:  # every face in this photo (people you don't know), except any to keep
            allf = [r[0] for r in d.execute("SELECT id FROM faces WHERE photo_id=?", (int(b["photo"]),))]
            ids = [i for i in allf if i not in keep]
            kept = len(allf) - len(ids)
            if allf and not ids:
                return jsonify(error="There are no other faces in this photo to delete.")
        cols = ", ".join("f." + c.strip() for c in FACES_COLS_ALL.split(","))
        rows = list(_in(d, f"SELECT {cols}, b.emb, b.thumb FROM faces f JOIN face_blobs b ON b.id=f.id WHERE f.id IN (?)", ids))
        if not rows:
            return jsonify(error="These faces are already gone. Reload the page.")
        face_data(d)  # up to date now, so it can just drop these faces afterwards
        before = _face_key(d)
        snap = snapshot(d)
        n = len(FACES_COLS_ALL.split(","))
        snap["deleted"] = [{"row": list(r)[:n], "emb": base64.b64encode(r[n]).decode(),
                            "thumb": base64.b64encode(r[n + 1]).decode() if r[n + 1] else None} for r in rows]
        bump_faces_version(d)
        for r in rows:
            d.execute("INSERT OR REPLACE INTO removed_faces(id, photo_id, emb) VALUES(?,?,?)", (r[0], r[1], r[n]))
            d.execute("DELETE FROM faces WHERE id=?", (r[0],))  # its thumbnail and data go with it
            d.execute("UPDATE photos SET nfaces=MAX(nfaces-1, 0) WHERE id=?", (r[1],))
        n = len(rows)
        if whole is not None and len(whole) > 1:
            resp = done(d, snap, f"Deleted {n:,} face{'s' if n != 1 else ''} of {len(whole):,} groups")
        elif whole is not None:
            resp = done(d, snap, f"Deleted all {n:,} face{'s' if n != 1 else ''} of {pname(d, whole[0]).replace('a group', 'an unnamed group')}", go="/")
        elif b.get("photo") is not None and kept:
            resp = done(d, snap, f"Deleted {n} face{'s' if n != 1 else ''}, kept {kept}")
        elif b.get("photo") is not None:
            resp = done(d, snap, f"Deleted {'the face' if n == 1 else f'all {n} faces'} in this photo")
        else:
            resp = done(d, snap, f"Deleted {n} face{'s' if n != 1 else ''}")
        face_data_dropped(d, before, [r[0] for r in rows])
        return resp

    @app.post("/api/faces/reject")
    def reject():
        """These faces are not this person: never suggest or add them to it again."""
        d = db()
        b = body()
        pid = int(b["person"])
        snap = snapshot(d, (), b["ids"])
        d.executemany("UPDATE faces SET not_person=? WHERE id=? AND (person_id IS NULL OR person_id<>?)",
                      [(pid, int(i), pid) for i in b["ids"]])
        return done(d, snap, f"{nfaces(b['ids'])} not {pname(d, pid)}")

    # ---- Backups (listed on the Folders page)
    def backups_html():
        bs = list_backups(db_path)
        pend = pending_restore_file(db_path)
        pname = pend.read_text(encoding="utf-8").strip() if pend.exists() else ""
        rows = "".join(
            f'<div class="frow"><span class="fname">{escape(b["time"])} · {escape(BACKUP_WHY.get(b["why"], b["why"]))}</span>'
            f'<span class="muted">{b["size"] / 1e6:,.0f} MB</span>'
            f'<button class="sm" data-name="{escape(b["path"].name)}" data-time="{escape(b["time"])}" '
            f'onclick="putBack(this)" title="Go back to the library as it was then">Put back…</button></div>' for b in bs)
        pending = ('<div class="ftask" style="margin:0 0 10px"><b>A backup will be put back the next time Whoto starts</b> '
                   f'<code class="notr">{escape(pname)}</code> <span class="muted">Close Whoto and open it again to finish.</span> '
                   '<button class="sm" onclick="putBack(null)">Cancel</button></div>') if pname else ""
        return (f'<h2 class="fh2">Backups</h2>{pending}<div class="fcard"><div class="fhead"><div class="ficon">{ic("shield", 22)}</div>'
                f'<div class="ftext"><div class="ftitle">{len(bs):,} backup{"s" if len(bs) != 1 else ""} of your library</div>'
                f'<div class="muted">Whoto saves a copy of everything you sorted once a day and before big steps '
                f'(taking a folder out, leaving out copies, deleting faces of groups, updating groups). '
                f'The newest {backup_conf(db_path)[1]} are kept (<a href="/settings">Settings</a>), plus the ones you make yourself. Your photos aren\'t in them, only the library.</div></div>'
                f'<div class="fact"><button onclick="backupNow(this)">{ic("shield", 16)}Back up now</button>'
                + (f'<button onclick="apiq(\'/api/backup/reveal\',{{}})" title="Open the backups folder">{ic("folder", 16)}</button>' if bs else "")
                + '</div></div>'
                + (f'<details class="fsubs"{" open" if pname else ""}><summary>Show the backups</summary>{rows}'
                   f'<p class="muted" style="margin:10px 0 0">Put back: go back to the library as it was then. It happens the next '
                   f'time Whoto starts, and the library as it is now is saved as a backup first.</p></details>'
                   if bs else "") + '</div>')

    @app.post("/api/backup/putback")
    def backup_putback():
        """Choose a backup to put back at the next start (or cancel that). Not now: Whoto is using the library."""
        b = body()
        f = pending_restore_file(db_path)
        if b.get("cancel"):
            f.unlink(missing_ok=True)
            return jsonify(ok=True, msg="Cancelled: no backup will be put back.")
        names = {x["path"].name: x for x in list_backups(db_path)}
        name = b.get("name", "")
        if name not in names:
            return jsonify(error="That backup isn't there any more. Reload the page.")
        try:
            with closing(sqlite3.connect(f"file:{names[name]['path']}?mode=ro", uri=True)) as s:
                s.execute("SELECT COUNT(*) FROM photos").fetchone()
        except sqlite3.Error:
            return jsonify(error="That backup can't be read (damaged?). Choose another one.")
        f.write_text(name, encoding="utf-8")
        return jsonify(ok=True, msg="Close Whoto and open it again to put this backup back.")

    @app.post("/api/backup")
    def backup_now():
        try:
            p = make_backup(db_path, "hand")
        except Exception as e:
            return jsonify(error=f"Couldn't save the backup: {e}")
        return jsonify(ok=True, label=f"Saved a backup ({p.stat().st_size / 1e6:,.0f} MB)")

    @app.post("/api/backup/reveal")
    def backup_reveal():
        bs = list_backups(db_path)
        err = reveal_in_folder(str(bs[0]["path"])) if bs else "No backups yet."
        return jsonify(error=err) if err else jsonify(ok=True)

    def auto_scan():
        """New photos, found automatically: a little after the start, then once a day (Settings → New photos), the
        folders are searched for new or changed photos and their faces read. They're grouped at the next Update groups
        (so Undo keeps working); what was found is noted for People and To do."""
        time.sleep(60)
        while True:
            con = None
            try:
                con = open_db(db_path)
                m = dict(con.execute("SELECT k, v FROM meta WHERE k IN ('autoscan', 'autoscan_last')").fetchall())
                roots = [p for p in scan_roots(con) if os.path.isdir(p)]
                due = time.time() - float(m.get("autoscan_last") or 0) > 20 * 3600
                if m.get("autoscan") != "off" and due and roots:
                    with job_lock:
                        busy = JOB["state"] == "running"
                        if not busy:
                            JOB.update(state="running", text="Looking for new photos (every day) …", done=0, total=0, stop=False,
                                       folders=[shown_path(r) for r in roots])
                    if not busy:
                        def prog(text, done_, total):
                            JOB.update(text=text, done=done_, total=total)
                        found, scanned, nf, removed = scan_folders(con, roots, models_dir, progress=prog, stop=lambda: JOB["stop"])
                        con.execute("INSERT OR REPLACE INTO meta VALUES('autoscan_last', ?)", (str(time.time()),))
                        if scanned or removed:
                            old = con.execute("SELECT v FROM meta WHERE k='autoscan_new'").fetchone()
                            o = json.loads(old[0]) if old else {"photos": 0, "faces": 0, "removed": 0}
                            con.execute("INSERT OR REPLACE INTO meta VALUES('autoscan_new', ?)", (json.dumps(
                                {"time": time.strftime("%Y-%m-%d %H:%M"), "photos": o["photos"] + scanned,
                                 "faces": o["faces"] + nf, "removed": o.get("removed", 0) + removed}),))
                        con.commit()
                        JOB.update(state="done", text=(f"Looked for new photos: {scanned:,} new or changed, {nf:,} new faces"
                                                       + (f", {removed:,} gone from disk" if removed else "")
                                                       + ". Update groups (on To do) sorts the new faces." if scanned or removed
                                                       else f"Looked for new photos: nothing new in {found:,} photos."))
                        if scanned:
                            places_start()
            except Exception as e:
                print(f"Couldn't look for new photos: {e}", flush=True)
                if JOB["state"] == "running" and JOB["text"].startswith("Looking for new photos"):
                    JOB.update(state="error", text=f"Looking for new photos stopped: {type(e).__name__}: {e}")
            finally:
                if con:
                    con.close()
            time.sleep(3600)
    app.start_auto_scan = lambda: threading.Thread(target=auto_scan, daemon=True).start()  # by `serve` (not in tests)

    def new_photos_note(d):
        """What the daily look for new photos found (until you close the note)."""
        r = d.execute("SELECT v FROM meta WHERE k='autoscan_new'").fetchone()
        if not r:
            return ""
        n = json.loads(r[0])
        bits = [f"{n['photos']:,} new photo{'s' if n['photos'] != 1 else ''}"] if n["photos"] else []
        if n["faces"]:
            bits.append(f"{n['faces']:,} new face{'s' if n['faces'] != 1 else ''}")
        if n.get("removed"):
            bits.append(f"{n['removed']:,} gone from disk")
        return (f'<div class="newnote">{ic("image", 18)}<span><b>Found {", ".join(bits)}</b> <span class="muted">(last looked {escape(n["time"])})</span>. '
                + ('The new faces are sorted when you <a href="/todo">update groups</a>.' if n["faces"] else "")
                + '</span><a class="btn" href="/photos">See the newest</a><button class="x" title="Close" onclick="newSeen(this)">×</button></div>')

    def daily_backup():  # at the start, then checked every hour while Whoto runs
        while True:
            try:
                _, age, why = BACKUP_EVERY[backup_conf(db_path)[0]]
                if age:
                    backup_if_old(db_path, why, age)
            except Exception as e:
                print(f"Couldn't save the automatic backup: {e}", flush=True)
            time.sleep(3600)
    threading.Thread(target=daily_backup, daemon=True).start()

    # ---- Duplicate photos: found in the background (the first time reads the candidate photos)
    COPIES = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "key": None, "pairs": []}

    def copies_key(d):
        return [(d.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone() or [0])[0] for k in ("faces_version", "photos_version")]

    def run_copies(key):
        con = connect_db(db_path)
        try:
            def prog(text, done, total):
                COPIES.update(text=text, done=done, total=total)
            pairs = find_copies(con, prog, lambda: COPIES["stop"])
            if COPIES["stop"]:
                COPIES.update(state="stopped", text="Stopped. Open the page again to carry on.")
            else:
                COPIES.update(state="done", key=key, pairs=pairs, text="")
        except Exception as e:
            COPIES.update(state="error", text=f"Couldn't look for copies: {type(e).__name__}: {e}")
        finally:
            con.close()

    def copies_ready(d, start=True):
        """The pairs of copies if they're up to date; else None (and the search is started)."""
        key = copies_key(d)
        if COPIES["key"] == key and COPIES["state"] == "done":
            return COPIES["pairs"]
        if start:
            with job_lock:
                if COPIES["state"] != "running":
                    COPIES.update(state="running", text="Starting …", done=0, total=0, stop=False)
                    threading.Thread(target=run_copies, args=(key,), daemon=True).start()
        return None

    def copies_now(d):
        """Sets of copies: [(kind, [photo rows], suggested keeper id)], biggest groups of copies first."""
        pairs = copies_ready(d, start=False) or []
        skip = {tuple(r) for r in d.execute("SELECT a, b FROM not_copies")}
        sets = copy_sets(pairs, skip)
        ids = sorted({p for _, ms in sets for p in ms})
        info = {r["id"]: r for r in _in(d, "SELECT id, path, width, height, size, taken, nfaces FROM photos WHERE id IN (?)", ids)}
        out = []
        for kind, ms in sets:
            rows = [info[m] for m in ms if m in info]
            if len(rows) > 1:
                out.append((kind, rows, best_copy(rows)))
        out.sort(key=lambda s: (s[0] != "same", -len(s[1]), s[1][0]["path"]))
        return out

    @app.route("/api/copies/status")
    def copies_status():
        return jsonify({k: v for k, v in COPIES.items() if k not in ("stop", "pairs", "key")})

    @app.route("/copies")
    def copies_page():
        d = db()
        tab = request.args.get("tab", "same")
        nleft = d.execute("SELECT COUNT(*) FROM left_out").fetchone()[0]
        intro = ('<h1>Duplicate photos</h1><p class="muted">The same photo in more than one place: copied into another folder, '
                 'or saved again smaller. Each copy counts the people in it again (in photo counts, Together and the groups). '
                 '<b>Leave out</b> the extra copies: Whoto keeps the best one (the biggest), moves names and confirmations '
                 'to it, and won\'t scan the copies again. <b>Your files aren\'t touched.</b> ↶ Undo brings copies back.</p>')
        if tab == "left":
            rows = d.execute("SELECT path, kept, time FROM left_out ORDER BY time DESC, path").fetchall()
            items = "".join(
                f'<div class="frow" data-path="{escape(r["path"])}"><span class="fname">{escape(shown_path(r["path"]))}'
                f'<span class="muted"> · copy of {escape(shown_path(r["kept"] or ""))} · {escape(r["time"] or "")}</span></span>'
                f'<button onclick="unleave(this)">Bring back</button></div>' for r in rows)
            body = (intro + copies_tabs(tab, None, None, nleft)
                    + (f'<p class="muted">Bring back: the next scan of its folder adds the photo again (as new: its faces '
                       f'aren\'t named).</p><div class="fcard">{items}</div>' if rows else '<p class="muted">No copies left out yet.</p>'))
            return page("Duplicate photos", body, "copies")
        if copies_ready(d) is None:
            body = (intro + '<div id="cpjob" class="scanjob"><div class="sjtext">Looking for copies …</div><div class="prog"><i></i></div>'
                    '<button class="sjstop" onclick="apiq(\'/api/copies/stop\',{})">Stop</button></div>'
                    '<p class="muted">The first time this reads the photos that look alike (about a minute for every 10,000); '
                    'after that it\'s quick.</p><script>copiesPoll()</script>')
            return page("Duplicate photos", body, "copies")
        sets = copies_now(d)
        same = [s for s in sets if s[0] == "same"]
        near = [s for s in sets if s[0] == "near"]
        show = same if tab == "same" else near
        pg, per = pg_arg(), per_arg("groups")
        rows = show[(pg - 1) * per: pg * per]

        def card(kind, phs, keep):
            k0 = next(r for r in phs if r["id"] == keep)
            tiles = []
            for r in phs:
                same_file = r["id"] != keep and r["size"] == k0["size"] and r["width"] == k0["width"]
                what = ("Identical file" if same_file else
                        f'Smaller ({r["width"]}×{r["height"]})' if (r["width"] or 0) * (r["height"] or 0) < (k0["width"] or 0) * (k0["height"] or 0)
                        else "Same size" if (r["width"], r["height"]) == (k0["width"], k0["height"]) else f'Bigger ({r["width"]}×{r["height"]})')
                tiles.append(
                    f'<label class="ctile{" keep" if r["id"] == keep else ""}" data-id="{r["id"]}">'
                    f'<a class="cimg" href="/photo/{r["id"]}" data-view="{r["id"]}" title="View photo"><img loading="lazy" src="/thumb/{r["id"]}.jpg"></a>'
                    f'<span class="crad"><input type="radio" name="k{phs[0]["id"]}" value="{r["id"]}"{" checked" if r["id"] == keep else ""} '
                    f'onchange="ckeep(this)"><b>Keep</b><i class="cwhat" data-what="{escape(what)}">{"Keep this one" if r["id"] == keep else escape(what)}</i></span>'
                    f'<span class="cpath" title="{escape(shown_path(r["path"]))}">{escape(shown_path(os.path.dirname(r["path"])))}'
                    f'<b>{escape(os.path.basename(r["path"]))}</b></span>'
                    f'<span class="muted cmeta">{r["width"]}×{r["height"]} · {(r["size"] or 0) / 1e6:.1f} MB · {r["nfaces"]} face{"s" if r["nfaces"] != 1 else ""}</span></label>')
            return (f'<div class="cset" data-kind="{kind}">{"".join(tiles)}<div class="cact">'
                    f'<button class="pri" onclick="leaveOut([this.closest(\'.cset\')])">Leave out the other{"s" if len(phs) > 2 else ""}</button>'
                    f'<button onclick="notCopies(this.closest(\'.cset\'))" title="They\'re different photos: don\'t show them here again">Not copies</button></div></div>')
        cards = "".join(card(*s) for s in rows)
        nout = sum(len(s[1]) - 1 for s in rows)
        bar = ""
        if tab == "same" and rows:
            bar = (f'<div class="bar sticky"><button class="pri" onclick="leaveOut([...document.querySelectorAll(\'.cset\')])">'
                   f'Leave out all {nout:,} copies on this page</button><span class="muted">keeps the one marked <b>Keep</b> in each</span>'
                   f'{per_select("groups", per, len(show))}</div>')
        elif rows:
            bar = ('<p class="note">These look almost the same but may be different shots taken a second apart. '
                   'Look at each (click to see it big) and only leave out real copies.</p>')
        empty = ('<p class="muted">No copies found. 🎉</p>' if tab == "same" else '<p class="muted">Nothing here.</p>')
        body = (intro + copies_tabs(tab, len(same), len(near), nleft) + bar
                + (f'<div class="csets">{cards}</div>' if rows else empty)
                + pager(pg, len(show), per, f"/copies?tab={tab}", "groups"))
        return page("Duplicate photos", body, "copies")

    def copies_tabs(tab, ns, nn, nl):
        t = lambda k, label, n: f'<a href="/copies?tab={k}" class="{"on" if tab == k else ""}">{label}{f" <span class=muted>{n:,}</span>" if n is not None else ""}</a>'
        return '<div class="tabs">' + t("same", "Copies", ns) + t("near", "Nearly the same shot", nn) + t("left", "Left out", nl) + '</div><br>'

    @app.post("/api/copies/stop")
    def copies_stop():
        COPIES["stop"] = True
        return jsonify(ok=True)

    @app.post("/api/copies/notcopies")
    def not_copies():
        d = db()
        ids = sorted({int(i) for i in body().get("photos", [])})
        d.executemany("INSERT OR IGNORE INTO not_copies(a, b) VALUES(?,?)", [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:]])
        d.commit()
        return jsonify(ok=True, label="Won't show these as copies again")

    @app.post("/api/copies/bringback")
    def copies_bringback():
        d = db()
        d.execute("DELETE FROM left_out WHERE path=?", (body().get("path", ""),))
        d.commit()
        return jsonify(ok=True, label="The next scan of its folder adds it again")

    @app.post("/api/copies/leaveout")
    def copies_leaveout():
        """Leave out copies: each set is {keep: photo, drop: [photos]}. Names and confirmations of the
        dropped copies' faces move to the matching faces of the photo kept; the copies leave the library
        and scans skip them. Undo puts them back."""
        d = db()
        fresh = COPIES["state"] == "done" and COPIES["key"] == copies_key(d)
        sets = []
        for s in body().get("sets", []):
            keep, drop = int(s["keep"]), sorted({int(x) for x in s.get("drop", [])} - {int(s["keep"])})
            if drop:
                sets.append((keep, drop))
        allp = [p for k, dr in sets for p in [k] + dr]
        have = {r[0]: r for r in _in(d, "SELECT * FROM photos WHERE id IN (?)", allp)}
        if not sets or any(p not in have for p in allp):
            return jsonify(error="Some of these photos are already gone. Reload the page.")
        ndrop = sum(len(dr) for _, dr in sets)
        if ndrop >= 20:
            try:
                backup_if_old(db_path, "copies", 3600)
            except Exception as e:
                return jsonify(error=f"Couldn't save a backup first, so nothing was changed: {e}")
        fd = face_data(d)
        pos = {int(f): i for i, f in enumerate(fd["ids"].tolist())}
        cols = [c.strip() for c in FACES_COLS_ALL.split(",")]
        fsel = ", ".join("f." + c for c in cols)
        faces = {}
        for r in _in(d, f"SELECT {fsel}, b.emb, b.thumb FROM faces f JOIN face_blobs b ON b.id=f.id WHERE f.photo_id IN (?)", allp):
            faces.setdefault(r[1], []).append(r)
        kept_faces = [r[0] for k, _ in sets for r in faces.get(k, [])]
        snap = snapshot(d, (), kept_faces)
        n = len(cols)
        snap["deleted"] = [{"row": list(r)[:n], "emb": base64.b64encode(r[n]).decode(),
                            "thumb": base64.b64encode(r[n + 1]).decode() if r[n + 1] else None}
                           for _, dr in sets for p in dr for r in faces.get(p, [])]
        pcols = [k for k in have[allp[0]].keys()]
        snap["photos"] = [[(0 if c == "nfaces" else have[p][c]) for c in pcols] for _, dr in sets for p in dr]
        snap["photo_cols"] = pcols
        rank = lambda r: 0 if r[8] is None else 3 if r[9] else 1 if r[11] else 2  # confirmed > came with the group > auto
        moved = 0
        now = time.strftime("%Y-%m-%d %H:%M")
        bump_faces_version(d, photos=True)
        for keep, drop in sets:
            kf = faces.get(keep, [])
            for p in drop:
                for r in faces.get(p, []):
                    if r[8] is None or r[0] not in pos or not kf:
                        continue
                    best = max(kf, key=lambda k: float(fd["E"][pos[r[0]]] @ fd["E"][pos[k[0]]]) if k[0] in pos else -2)
                    if best[0] in pos and float(fd["E"][pos[r[0]]] @ fd["E"][pos[best[0]]]) > 0.8 and rank(r) > rank(best):
                        d.execute("UPDATE faces SET person_id=?, pinned=?, auto=? WHERE id=?", (r[8], r[9], r[11], best[0]))
                        kf = [k if k[0] != best[0] else tuple(list(k[:8]) + [r[8], r[9], k[10], r[11]] + list(k[12:])) for k in kf]
                        moved += 1
                d.execute("INSERT OR REPLACE INTO left_out(path, kept, time) VALUES(?,?,?)", (have[p]["path"], have[keep]["path"], now))
                d.execute("DELETE FROM photos WHERE id=?", (p,))  # its faces go with it
        dropped = {p for _, dr in sets for p in dr}
        COPIES["pairs"] = [x for x in COPIES["pairs"] if x[0] not in dropped and x[1] not in dropped]
        label = (f"Left out {ndrop:,} cop{'ies' if ndrop != 1 else 'y'}" + (f", kept {len(sets):,} photos" if len(sets) > 1 else "")
                 + (f" ({moved:,} names moved to the photo kept)" if moved else ""))
        resp = done(d, snap, label)
        if fresh:
            COPIES["key"] = copies_key(d)  # the list above is already up to date: no need to look again
        return resp

    # ---- Export: one folder per person (in the background)
    EXP = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "out": ""}

    # ---- Places: where photos were taken (read in the background; the map itself comes from OpenStreetMap)
    PLACES = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "key": None}
    places_dir = APP_DIR / "places"

    def places_key(con):
        return list(con.execute("SELECT COUNT(*), IFNULL(MAX(id), 0) FROM photos").fetchone())

    def run_places(key):
        con = connect_db(db_path)
        try:
            def prog(text, done, total):
                PLACES.update(text=text, done=done, total=total)
            read_locations(con, places_dir, prog, lambda: PLACES["stop"])
            if PLACES["stop"]:
                PLACES.update(state="stopped", text="Stopped. Open Places again to carry on.")
            else:
                PLACES.update(state="done", key=key, text="")
        except Exception as e:
            PLACES.update(state="error", text=f"Couldn't finish reading the places ({type(e).__name__}: {e}). "
                                              "Open Places again to try again.")
        finally:
            con.close()

    def places_start(d=None):
        """Reads the locations of photos not read yet, in the background. True if it's running."""
        con = d or connect_db(db_path)
        try:
            with job_lock:
                if PLACES["state"] == "running":
                    return True
                key = places_key(con)
                if PLACES["key"] == key:
                    return False
                todo = con.execute("SELECT EXISTS(SELECT 1 FROM photos p LEFT JOIN photo_gps g ON g.photo_id=p.id "
                                   "WHERE g.photo_id IS NULL) OR EXISTS(SELECT 1 FROM photo_gps WHERE lat IS NOT NULL "
                                   "AND place IS NULL)").fetchone()[0]
                if not todo:
                    PLACES["key"] = key
                    return False
                PLACES.update(state="running", text="Starting …", done=0, total=0, stop=False)
            threading.Thread(target=run_places, args=(key,), daemon=True).start()
            return True
        finally:
            if d is None:
                con.close()

    def places_at_start():
        try:
            ensure_map_files(places_dir)
        except Exception:
            pass  # no internet now: tried again when a map is opened
        try:
            places_start()
        except Exception as e:
            print(f"Couldn't read where photos were taken: {e}", flush=True)
    threading.Thread(target=places_at_start, daemon=True).start()

    @app.route("/lib/<name>")
    def map_lib(name):
        """The map's code and world outline, from this computer."""
        if name not in MAP_LIB and name != "world.json":
            abort(404)
        f = places_dir / "lib" / name
        if not f.exists():
            try:
                ensure_map_files(places_dir)
            except Exception:
                abort(404)
        return send_file(f, max_age=7 * 86400)

    @app.route("/api/towns")
    def towns():
        """The biggest towns in this part of the map: [name, lat, lon], for names on the offline map."""
        try:
            s_, w, n, e = (float(request.args[k]) for k in ("s", "w", "n", "e"))
        except (KeyError, ValueError):
            abort(400)
        try:
            gz = gazetteer(places_dir)
        except Exception:
            return jsonify([])
        lat, lon = gz["lat"], gz["lon"]
        m = (lat >= s_) & (lat <= n)
        if e - w < 360:
            w0 = (w + 180) % 360 - 180  # the map may show the world more than once: compare on one copy
            x = (lon - w0) % 360
            m &= x <= e - w
        idx = np.nonzero(m)[0]
        idx = idx[np.argsort(-gz["pop"][idx], kind="stable")][:150]
        return jsonify([[gz["short"][i], float(lat[i]), float(w + (lon[i] - w) % 360) if e - w < 360 else float(lon[i])]
                        for i in idx])

    @app.route("/api/places/status")
    def places_status():
        return jsonify({k: v for k, v in PLACES.items() if k not in ("stop", "key")})

    @app.post("/api/places/stop")
    def places_stop():
        PLACES["stop"] = True
        return jsonify(ok=True)

    def places_who(pids, show):
        """SQL for Places: only photos that all these people are in (or the Show filter)."""
        pids = (pids,) if isinstance(pids, int) else tuple(pids or ())
        return ("".join(f" AND g.photo_id IN (SELECT photo_id FROM faces WHERE person_id={int(i)})" for i in pids)
                if pids else show_sql(show, "p"))

    def places_points(d, pids, show=""):
        """[photo, lat, lon] of every photo with a location (that these people are all in; or only with people), newest first."""
        def make():
            q = ("SELECT g.photo_id, g.lat, g.lon FROM photo_gps g JOIN photos p ON p.id=g.photo_id WHERE g.lat IS NOT NULL"
                 + places_who(pids, show) + " ORDER BY p.taken IS NULL, p.taken DESC, p.id DESC")
            return [[r[0], round(r[1], 5), round(r[2], 5)] for r in d.execute(q)]
        return memo(("places", pids, show), make)

    @app.route("/places")
    def places_page():
        d = db()
        try:
            focus = int(request.args.get("photo") or 0) or None
            box = [float(x) for x in request.args.get("box", "").split(",")] if request.args.get("box") else None
            if box and (len(box) != 4 or not all(math.isfinite(x) for x in box)):
                box = None
        except ValueError:
            abort(404)
        running = places_start(d)
        ppl = people_arg(d)
        pids = tuple(i for i, _ in ppl)  # only the photos all of them are in
        show = "" if pids else show_arg()
        pts = places_points(d, pids, show)
        whon = escape(who_text(ppl)) if ppl else ""
        fc = None
        if focus:
            r = d.execute("SELECT lat, lon FROM photo_gps WHERE photo_id=? AND lat IS NOT NULL", (focus,)).fetchone()
            fc = [r[0], r[1]] if r else None
        n = len(pts)
        what = {"": "", "people": " with people", "named": " with people you named"}[show]
        head = (f'<h1>Places{" · " + whon if ppl else ""}</h1>'
                f'<p class="muted">{n:,} photos{(" with " + whon) if ppl else what} have a location: where the phone or camera was when '
                'it took them. Click a bubble to zoom in, click a photo to open it. The photos in view are listed under the map.</p>'
                + who_bar(d, "person", ppl, "Whose photos")
                + ("" if ppl else show_tabs("/places", show, '<a href="/nopeople" class="tright">Photos without people →</a>')))
        job = ('<div id="pljob" class="scanjob"><div class="sjtext">Reading where photos were taken …</div><div class="prog"><i></i></div>'
               '<button class="sjstop" onclick="apiq(\'/api/places/stop\',{})">Stop</button></div>'
               '<p class="muted">The first time this reads every photo (only the few bytes where the location is kept, '
               'a few minutes for all of them). New photos are read after each scan.</p><script>placesPoll()</script>'
               if running else "")
        if PLACES["state"] == "error" and not running:
            job = f'<p class="note">{escape(PLACES["text"])}</p>'
        if not n:
            return page("Places", head + job + ("" if running else
                        '<p class="muted">None of these photos have a location. Phones save one when location is on '
                        'for the camera; most cameras don\'t.</p>'), "places")
        data = json.dumps({"pts": pts, "focus": fc, "box": box}).replace("</", "<\\/")
        body = (head + job + f'{LEAFLET}{LEAFLET_CLUSTER}<div id="map" class="map"></div>'
                + '<div class="mhead"><div class="month" id="mvis"></div></div><div class="photos" id="mphotos"></div>'
                '<p><button id="mmore" style="display:none">Show more</button></p>'
                + ('<p class="muted" style="font-size:13px">The map is drawn on this computer (offline map: <a href="/settings">Settings</a>). '
                   'Place names: GeoNames; country outlines: Natural Earth.</p>' if map_offline(d) else
                   '<p class="muted" style="font-size:13px">The map pictures come from OpenStreetMap over the internet; your photos '
                   'and their locations stay on this computer. Without internet, a plainer map drawn on this computer '
                   'is shown instead. Place names: GeoNames; country outlines: Natural Earth.</p>')
                + 
                f'<script>PLACESDATA={data};placesMap()</script>')
        return page("Places", body, "places")

    def export_target(d, b):
        if not (b.get("path") or "").strip():
            return None, "Type the folder to export to, for example D:\\People."
        out = local_path(b["path"])
        parent = os.path.dirname(out.rstrip("/\\")) or out
        if not os.path.isdir(out) and not os.path.isdir(parent):
            return None, f"Can't find {b['path']} or the folder it would go in. Check the spelling (for example D:\\People)."
        r = inside_roots(d, out)
        if r and b.get("mode") != "csv":
            return None, (f"That's inside a folder Whoto scans ({shown_path(r)}): the copies would be found as new photos. "
                          "Pick a folder outside it, for example D:\\People.")
        return out, None

    @app.route("/api/export/count")
    def export_count():
        d = db()
        ps = request.args.get("persons")
        rows = export_rows(d, [int(x) for x in ps.split(",") if x] if ps else None)
        return jsonify(people=len({r[0] for r in rows}), photos=len(rows), bytes=sum(r[4] or 0 for r in rows))

    @app.post("/api/export")
    def export_start():
        d = db()
        b = body()
        out, err = export_target(d, b)
        if err:
            return jsonify(error=err)
        mode = b.get("mode") if b.get("mode") in ("copy", "hardlink", "csv") else "copy"
        pids = [int(p) for p in b["persons"]] if b.get("persons") else None
        with job_lock:
            if EXP["state"] == "running":
                return jsonify(error="An export is already running.")
            EXP.update(state="running", text="Starting …", done=0, total=0, stop=False, out=out)

        def run():
            con = connect_db(db_path)
            try:
                people, wrote, there, missing = export_people(
                    con, out, mode, pids, lambda t, dn, n: EXP.update(text=t, done=dn, total=n), lambda: EXP["stop"])
                what = ("Wrote the list (people.csv)" if mode == "csv" else
                        f"{wrote:,} photo{'s' if wrote != 1 else ''} {'copied' if mode == 'copy' else 'linked'}"
                        + (f", {there:,} were already there" if there else "")
                        + (f", {missing:,} not found on disk" if missing else ""))
                EXP.update(state="stopped" if EXP["stop"] else "done",
                           text=("Stopped: " if EXP["stop"] else "Done: ") + f"{people:,} {'person' if people == 1 else 'people'}. {what}.")
            except Exception as e:
                EXP.update(state="error", text=str(e) if isinstance(e, ValueError) else f"The export stopped: {type(e).__name__}: {e}")
            finally:
                con.close()
        threading.Thread(target=run, daemon=True).start()
        return jsonify(ok=True)

    @app.route("/api/export/status")
    def export_status():
        return jsonify({k: v for k, v in EXP.items() if k != "stop"} | {"shown": shown_path(EXP["out"])})

    @app.post("/api/export/stop")
    def export_stop():
        EXP["stop"] = True
        return jsonify(ok=True)

    @app.post("/api/export/reveal")
    def export_reveal():
        p = os.path.join(EXP["out"], "people.csv") if EXP["out"] else ""
        err = reveal_in_folder(p) if p and os.path.exists(p) else "Nothing exported yet."
        return jsonify(error=err) if err else jsonify(ok=True)

    @app.route("/api/copies/count")
    def copies_count():
        d = db()
        if copies_ready(d) is None:
            return jsonify(n=None)
        return jsonify(n=sum(len(phs) - 1 for kind, phs, _ in copies_now(d) if kind == "same"))

    @app.post("/api/recluster")
    def api_recluster():
        """Update groups, in the background like a scan (it takes 20 s to a minute on a big library): the page
        shows its steps from /api/folders/status. Never two at once, nor during a scan (which updates them too)."""
        with job_lock:
            if JOB["state"] == "running":
                return jsonify(error="Whoto is busy (scanning or updating groups). Try again when it's done.")
            JOB.update(state="running", text="Updating groups …", done=0, total=0, stop=False, folders=[])

        def run():
            con = open_db(db_path)
            try:
                try:  # updating clears Undo, so keep a copy from before (unless there's a recent one)
                    JOB.update(text="Saving a backup first …")
                    backup_if_old(db_path, "update", 3600)
                except Exception as e:
                    print(f"Couldn't save a backup before updating groups: {e}", flush=True)
                recluster(con, progress=lambda m: JOB.update(text=f"Updating groups · {m}"))
                JOB.update(state="done", text="Groups updated.")
            except Exception as e:
                JOB.update(state="error", text=f"Updating groups stopped: {type(e).__name__}: {e}")
            finally:
                con.close()
        threading.Thread(target=run, daemon=True).start()
        return jsonify(ok=True)

    return app


def cmd_serve(args):
    put_back_pending(args.db)  # a backup chosen on the web page, put back now that nothing uses the library
    if not Path(args.db).exists():  # the first start: a new, empty library; folders are added on the Folders page
        Path(args.db).parent.mkdir(parents=True, exist_ok=True)
        open_db(args.db).close()
        print(f"A new library: {args.db}. Add your photo folders on the Folders page.")
    app = create_app(args.db, args.models)
    app.start_auto_scan()
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Whoto is running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        import threading
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=args.port, threaded=True)
