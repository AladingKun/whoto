"""What the pages share: the library connection, page layout, photo grids, page counts, background jobs."""

import hashlib
import json
import os
import re
import sqlite3
import time
import traceback
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from .. import device
from ..backups import backup_conf, BACKUP_EVERY, backup_if_old
from ..albums import about_people
from ..common import APP_DIR, SIDE_TURN
from ..db import connect_db, face_data, face_state, get_settings, open_db
from ..family import all_relations, REL_GEN, rel_problems, rel_role, relations_of, ROLE_LABEL, role_name, ROLE_ORDER
from ..grouping import maybe_faces, person_fits, side_faces, UNSURE_MARGIN
from ..paths import can_pick_folder, scan_roots, shown_path
from ..places import OWN_TODO, ensure_map_files, map_offline, read_locations, read_own_dates
from ..scan import scan_folders, scan_notes
from ..strangers import judge
from . import gallery
from .icons import ic
from .langs import I18N_ZH, LANGS, SERVER_EN


# The pages' look and code, and the script that translates them, kept as plain files next to this one
_STATIC = Path(__file__).resolve().parent / "static"
I18N_JS, CSS = ((_STATIC / f).read_text(encoding="utf-8") for f in ("i18n.js", "whoto.css"))
# the pages' script, put together from its parts. Page.js comes first (what the others use); photo-select.js must hear a click
# before viewer.js, and face-menu.js closes an open menu before photo-select.js opens one
JS_PARTS = ("idiomorph.min", "page", "motion", "people-cards", "page-parts", "family", "gallery", "scroll", "rail", "meta", "faces", "names", "face-menu", "photo-select", "favourites", "albums", "trash", "cleanup", "compare", "same-person",
            "viewer", "pictures", "todo", "add-face", "folders", "strangers", "photo-page", "zoom", "chips", "filter", "places", "export", "progress")
JS = "\n".join((_STATIC / "js" / f"{f}.js").read_text(encoding="utf-8") for f in JS_PARTS)


def build(app, db_path, models_dir):
    """Make what the pages share, for one app and library. Returns it all as one object (S)."""
    from flask import abort, g, jsonify, request, Response
    from markupsafe import escape
    import queue
    import threading

    cache = APP_DIR / "cache"
    cache.mkdir(parents=True, exist_ok=True)

    with closing(open_db(db_path)) as con:
        device.load(con)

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
    making = {}

    def memo(key, make):
        def version():
            with wlock:
                return watch.execute("PRAGMA data_version").fetchone()[0]
        ver, hit = version(), memos.get(key)
        if hit and hit[0] == ver:
            return hit[1]
        with wlock:
            if len(making) > 300 and not any(x.locked() for x in making.values()):
                making.clear()
            mine = making.setdefault(key, threading.RLock())
        with mine:  # two pages that need the same thing: the second one waits for the first
            ver, hit = version(), memos.get(key)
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
        """Every photo id (sorted; not the missing ones) and its place when sorted newest first (undated last).
        Counting or sorting photos in the database is slow, and photos only change in a scan."""
        key = (d.execute("SELECT IFNULL(MAX(id), 0) FROM photos").fetchone()[0],
               (d.execute("SELECT v FROM meta WHERE k='photos_version'").fetchone() or [0])[0])
        if pmeta.get("v", {}).get("key") != key:
            cur = d.cursor()
            cur.row_factory = None
            rows = cur.execute("SELECT id, taken, error IS NULL FROM photos WHERE missing_since IS NULL ORDER BY id").fetchall()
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
        tabs = [("people", "/", "People", "people"), ("photos", "/photos", "Photos", "image"), ("favs", "/photos?favorite=1", "Favourites", "star"),
                ("calendar", "/photos?as=calendar", "Calendar", "calendar"), ("places", "/photos?as=map", "Places", "map"),  # the same photos, looked at another way
                *([("trash", "/trash", "Trash", "trash")] if nav == "trash" or S.in_trash(d) else []),
                ("albums", "/albums", "Albums", "albums"), ("peoplemap", "/peoplemap", "Family", "network"), ("todo", "/todo", "Review", "todo"),
                ("settings", "/settings", "Settings", "sliders")]
        SUB = ("favs", "calendar", "places", "trash")  # belong to Photos
        nav = {"folders": "settings"}.get(nav, nav)  # where they live now
        if nav in ("cleancopies", "cleansimilar"):
            nav, body = "todo", '<a class="crumb" href="/cleanup">‹ Clean up</a>' + body
        if nav in ("suggest", "check", "unsorted", "strangers", "edits", "cleanup"):  # the jobs of Review: show where you came from
            nav = "todo"
            if 'class="svtop"' not in body:  # (Same person? has it in its own line)
                body = '<a class="crumb" href="/todo">‹ Review</a>' + body
        mine, at = S.pinned_albums(d), request.view_args.get("a") if request.endpoint == "album_page" else None
        pinned = ('<div class="navalb"><button type="button" onclick="albNew()" title="Create album" aria-label="Create album">＋</button>'
                  + ('<button type="button" class="nfold" onclick="navAlbums()" title="Show or hide pinned albums" aria-label="Show or hide pinned albums"><i></i></button>' if mine else "")
                  + "</div>" + "".join(f'<a href="/album/{a}" class="sub pinned{" on" if a == at else ""}" data-album="{a}" data-kind="{k}" title="{escape(n)}">{ic("albums", 18)}<span class="notr">{escape(n)}</span></a>' for a, n, k in mine))
        navh = "".join(f'<a href="{u}" class="{"sub" if k in SUB else "low" if k == "settings" else ""}{" on" if nav == k else ""}">{ic(i, 18 if k in SUB else 20)}<span>{t}</span></a>' + (pinned if k == "albums" else "") for k, u, t, i in tabs)
        people_js = memo("people_js", lambda: json.dumps(memo("named", lambda: named_people(d)), ensure_ascii=False).replace("</", "<\\/"))
        last = d.execute("SELECT id, label FROM undo ORDER BY id DESC LIMIT 1").fetchone()
        undo_btn = (f'<button id="undo" class="undo" data-step="{last["id"]}|{escape(last["label"])}" onclick="undo()" title="Undo: {escape(last["label"])} (Ctrl+Z)">'
                    f'{ic("undo", 16)}<span>Undo</span><span class="ulbl">{escape(last["label"])}</span></button>' if last else
                    f'<button id="undo" class="undo" onclick="undo()" hidden>{ic("undo", 16)}<span>Undo</span><span class="ulbl"></span></button>')
        la, th = lang(), theme()
        return (f'<!doctype html><html lang="{LANGS[la]["html"] if la in LANGS else "en"}"' + (f' data-theme="{th}"' if th != "auto" else "") + '><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                + (f'<script src="/i18n/{la}.js?v={I18N_V[la]}"></script>' if la in LANGS else "")
                + f'<title>{escape(title)} · Whoto</title><link rel="icon" type="image/png" href="/icon.png"><style>{CSS_T[th]}</style><script>{JS}</script>'
                + ('<script>MAPOFF=1</script>' if memo("mapoff", lambda: map_offline(d)) else "")
                + '</head><body>'
                f'<aside class="side"><a class="logo" href="/"><span class="lg"></span><b class="notr">Whoto</b></a><nav>{navh}</nav>'
                f'<div class="sfoot"><a href="/about" title="Your photos stay on this computer">{ic("lock", 16)}<span>Local library<small>{nphotos:,} photos</small></span></a>'
                f'<button class="navm" onclick="navMini()" title="Narrow menu" aria-label="Narrow menu">{ic("side", 16)}</button></div></aside>'
                f'<div class="app"><header>'
                + ('<button class="hback" onclick="history.back()" title="Back" aria-label="Back">←</button><script>ownWindow()</script>' if OWN_WINDOW["up"] else "") +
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
        if kind == "photos":
            return gallery.per_view(PER_DEFAULT[kind])
        if kind == "people":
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
        inf += f' data-page="{pg}" data-per="{per}"' if inf else ""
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

    photo_grid, photo_cells, photo_bar = gallery.make(db, lambda *a: _in(*a), pager, MONTHS, month_of, lambda *a: S.star(*a))

    def pg_arg():
        try:
            return max(1, int(request.args.get("page", 1)))
        except ValueError:
            return 1

    def people_summary(d):
        """Every person with faces: {id, name, np (photos), nd (days, from photo dates), cover (face id)}.
        Counts and cover faces come from the face cache: reading them from the database means
        reading every face row, which takes seconds on a big library."""
        fd = face_data(d)
        person, conf = state(d)[:2]
        m = np.nonzero(person >= 0)[0]
        pd = np.unique((person[m] << 32) | fd["photo"][m])  # each person with each of their photos, once (as one number: much quicker to sort)
        pd = np.stack([pd >> 32, pd & 0xFFFFFFFF], 1)
        nphotos = dict(zip(*[a.tolist() for a in np.unique(pd[:, 0], return_counts=True)]))
        # on how many different days (photos without a date don't count)
        day, tk = {}, {}
        for pid, t in d.execute("SELECT id, substr(taken, 1, 10) FROM photos WHERE taken IS NOT NULL"):
            day[pid] = day.setdefault(("d", t), len(day))
            tk[pid] = t
        last = {}  # the day each person was last in a photo
        if len(m):
            for pr, ph in pd.tolist():
                t = tk.get(ph)
                if t and t[:4].isdigit() and t > last.get(pr, ""):
                    last[pr] = t
            dd = np.array([day.get(int(p), -1) for p in pd[:, 1].tolist()], np.int64)
            on = np.unique((pd[dd >= 0, 0] << 32) | dd[dd >= 0]) >> 32
            ndays = dict(zip(*[a.tolist() for a in np.unique(on, return_counts=True)]))
        else:
            ndays = {}
        quality = fd["score"][m] * np.minimum(fd["px"][m], 160)
        side = side_faces(d, fd["ids"][m])
        o = m[np.lexsort((-quality, -conf[m], side, person[m]))]  # per person: not side-on, confirmed, clearest first
        first = np.ones(len(o), bool)
        first[1:] = person[o[1:]] != person[o[:-1]]
        cover = dict(zip(person[o[first]].tolist(), fd["ids"][o[first]].tolist()))
        cover.update(chosen_covers(d))
        return [dict(id=r["id"], name=r["name"], np=nphotos[r["id"]], nd=ndays.get(r["id"], 0), cover=cover[r["id"]],
                     fav=r["fav"] or 0, mark=r["mark"] or 0, last=last.get(r["id"], ""))
                for r in d.execute("SELECT id, name, fav, mark FROM persons") if r["id"] in nphotos]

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
        names = {r[0]: r[1] for r in d.execute("SELECT id, name FROM persons WHERE name IS NOT NULL")}
        fd, person = face_data(d), state(d)[0]
        m = np.isin(person, list(names))
        pp = np.unique(np.stack([person[m], fd["photo"][m]], 1), axis=0)[:, 0] if m.any() else np.zeros(0, np.int64)
        up, cnt = np.unique(pp, return_counts=True)
        rows = sorted(((p, names[p], n) for p, n in zip(up.tolist(), cnt.tolist())), key=lambda r: (-r[2], r[0]))
        have = {r[0]: r[1] for r in _in(d, "SELECT id, person_id FROM faces WHERE id IN (?)",
                                        [covers[r[0]] for r in rows if r[0] in covers])}
        for p, f in chosen_covers(d).items():
            covers[p] = f
            have[f] = p
        for r in rows:
            if have.get(covers.get(r[0])) != r[0]:  # new person, or their cover face moved: pick again
                covers[r[0]] = d.execute("SELECT id FROM faces WHERE person_id=? ORDER BY IFNULL(turn,9)<?, pinned DESC, "
                                         "score*MIN(px,160) DESC LIMIT 1", (r[0], SIDE_TURN)).fetchone()[0]
        return [dict(id=r[0], name=r[1], n=r[2], cover=covers[r[0]]) for r in rows]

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
        T, la = server_words(), lang()
        role = LANGS[la]["text"].get(role, role) if la in LANGS else role
        return T["rel"].format(a=nm_(names.get(a, "")), b=nm_(names.get(b, "")), role=kw_(role.lower() if T["role_case"] == "lower" else role))

    def rel_problem_text(d, p, names=None, would=False, html=False):
        """One rel_problems() problem, in words (would: about adding one, "would have 3 parents"; html: names and
        relation words highlighted). These hold names and lists, so they're made here rather than translated in the
        browser like the rest of the page: the Chinese is written out, the other languages fill in templates
        (langs.SERVER_EN and each language's "server")."""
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
        T, (comma, and_) = server_words(), list_words()
        T = {k: re.sub(r"\[\[(.+?)\]\]", lambda m: kw_(m.group(1)), v) for k, v in T.items()}
        if p["kind"] == "loop":
            return T["loop_would" if would else "loop"].format(people=comma.join(n(i) for i in p["people"]), phrases=T["sep"].join(phrases))
        if p["kind"] == "parents":
            k = p.get("kids", 1)
            cs, ps = p["people"][:k], p["people"][k:]
            return T["parents_would" if would else "parents" if k == 1 else "parents_many"].format(
                kids=and_.join(n(c) for c in cs), count=len(ps), parents=comma.join(n(x) for x in ps))
        if p["kind"] == "twice":
            return T["twice"].format(phrases=(T["also"] or and_).join(phrases))
        younger, older = p["people"]
        return T["above"].format(first=phrases[0], older=n(older), younger=n(younger))

    def server_words():
        """The sentences the server writes itself, in the page's language (English where one is missing)."""
        return {**SERVER_EN, **LANGS.get(lang(), {}).get("server", {})}

    def list_words():
        return LANGS[lang()]["list"] if lang() in LANGS else [", ", " and "]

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
            u = np.intersect1d(fd["photo"][m], po["ids"])  # not the missing ones
            pos = np.clip(np.searchsorted(po["ids"], u), 0, max(len(po["ids"]) - 1, 0))
            u = u[np.argsort(po["rank"][pos], kind="stable")] if len(po["ids"]) else u
            return int(m.sum()), [{"id": int(x), "taken": po["taken"].get(int(x))} for x in u]
        nf, phs = memo(("photos", pid), make)
        np_ = len(phs)
        name = escape(p["name"] or "")
        ys = [x["taken"][:4] for x in phs if x["taken"] and x["taken"][:4].isdigit() and x["taken"][:4] > "1000"]
        span = f"{min(ys)}–{max(ys)}" if ys and min(ys) != max(ys) else ys[0] if ys else ""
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
                f'<div class="muted">{np_:,} photos{f" · {span}" if span else ""} · {nf:,} faces{" · not confirmed yet — give it a name to keep it" if not p["locked"] else ""}</div></div>'
                + f'<div class="bar"><div class="btngroup"><a class="btn" href="/photos?who={pid}" title="Search and filter all photos, starting with this person">{ic("image", 16)}Open in Photos</a>'
                + (f'<a class="btn icb" href="/photos?who={pid}&as=map" title="Where the {npl:,} photos of {name or "this person"} with a location were taken" aria-label="Places">'
                   f'{ic("map", 16)}</a>' if npl else "")
                + f'<a class="btn icb" href="/photos?who={pid}&as=calendar" title="The days {name or "this person"} is in photos" aria-label="Calendar">{ic("calendar", 16)}</a></div>'
                + f'<details class="more"><summary class="btn" title="More: merge, break up, delete">{ic("more", 16)}More</summary><div class="menu">'
                + (f'<button data-who="{name}" onclick="exportDlg([{pid}],this.dataset.who)"><b>Export their photos…</b>'
                   f'<span>Copy every photo of {name} into a folder (or just make a list).</span></button><hr>' if p["name"] else "")
                + f'<button onclick="pickPerson(\'Merge everyone here into…\',{{exclude:{pid}}}).then(p=>mergeInto({pid},p))">'
                f'<b>Merge into…</b><span>Same person as someone else? Move all of these faces there.</span></button>'
                + (f'<button onclick="yearOut({pid},{0 if p["no_year"] else 1})"><b>{"Show in Year in photos" if p["no_year"] else "Leave out of Year in photos"}</b>'
                   f'<span>{"They can be in the yearly summaries again." if p["no_year"] else "They stay in People and in your photos, but not in the yearly summaries."}</span></button>'
                   if p["name"] else "") +
                f'<hr><button class="mdanger" onclick="if(confirm(\'Break up this group? Its faces go to Individual faces and the name is removed. (Undo can bring it back.)\'))api(\'/api/person/{pid}/dissolve\',{{}},\'/\')">'
                f'<b>Break up group</b><span>Not one person? Its faces go back to Individual faces.</span></button>'
                f'<button class="mdanger" data-who="{name or "this group"}" onclick="delGroup({pid},this.dataset.who,{nf})">'
                f'<b>Delete all faces…</b><span>For strangers: removes every face here from Whoto. Asks first.</span></button>'
                f'</div></details></div></div>'
                f'<div class="tabs"><a href="/p/{pid}" class="{"on" if tab == "photos" else ""}">Photos</a>'
                + f'<a href="/p/{pid}?tab=life" class="{"on" if tab == "life" else ""}" title="Their best photo of every year">Through the years</a>'
                + (f'<a href="/p/{pid}?tab=family" class="{"on" if tab == "family" else ""}" title="Parents, children, siblings …">Family</a>'
                   if p["name"] else "")
                + f'<a href="/p/{pid}?tab=faces" class="{"on" if tab == "faces" else ""}">Review faces</a>'
                + (f'<a href="/p/{pid}?tab=maybe" class="{"on" if tab == "maybe" else ""}" title="Faces that look like {name or "this person"} but aren\'t in this group (some Whoto gave to someone else): pick the ones that are them">Look-alikes</a>'
                   if p["locked"] else "") + '</div>')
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
                fit = person_fits(fd, mi, person_, conf, auto, thr)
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
                    f'<button class="danger" data-needsel disabled onclick="delSel()" title="Not a face, or a face that shouldn\'t be used at all: removes it from Whoto">Delete faces</button>'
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
        elif tab == "life":
            body = S.life_html(d, pid)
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
                body = f'<p class="muted">No more faces that look like {who}. Update groups (on Review), or confirm more faces, to find others.</p>'
        else:
            body = S.photo_list(S.Filter(d, request.args, of=pid))[1]
        return page(p["name"] or "Unnamed person", head + body)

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

    LEAFLET = '<link rel="stylesheet" href="/lib/leaflet.css"><script src="/lib/leaflet.js"></script>'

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

    @app.route("/todo")
    def todo():
        """Review: everything left to sort out, one thing to start with and the rest as a list. The two slow counts
        (questions and faces to check) are filled in by /api/todo/counts after the page shows."""
        d = db()
        people, U = memo("people", lambda: people_summary(d)), unnamed(d)
        small, big = len(U["likely"]), len(U["name"])
        unsorted_n = len(unsorted_sets(d)["worth"])
        changes = d.execute("SELECT COUNT(*) FROM undo").fetchone()[0]
        lr = d.execute("SELECT v FROM meta WHERE k='last_regroup'").fetchone()
        last = json.loads(lr[0])["time"] if lr else None

        TICON = {"q": "merge", "check": "scan", "name": "pen", "strangers": "userx", "unsorted": "inbox", "edits": "pen", "clean": "copy"}

        def task(key, num, unit, title, text, href):
            n = '<i class="wait"></i>' if num is None else f'{num:,} {unit}{"s" if num != 1 else ""}' if unit else ""
            return (f'<div class="task" id="t-{key}"><span class="ticon k-{key}">{ic(TICON[key], 20)}</span>'
                    f'<div class="ttext"><a class="tgo" href="{href}">{title}</a><div class="muted">{text}</div></div>'
                    f'<span class="tnum"{"" if num is None else f" data-n={num}"}>{n}</span>{ic("chevron", 18)}</div>', num)
        secs = [("People", [
            task("q", None, "group", "Suggested matches", "Groups that may be someone you named.", "/suggest"),
            task("check", None, "face", "Possible mistakes", "Faces that may be with the wrong person.", "/check"),
            task("name", big, "group", "People to name", "People you may know, still without a name.", "/strangers?tab=name"),
            task("strangers", small, "group", "Unfamiliar people", "People you probably don’t know.", "/strangers"),
            task("unsorted", unsorted_n, "face", "Individual faces", "Faces that aren’t in any group.", "/unsorted")]),
            ("Photos", [
                task("clean", "", "", "Clean up photos", "Photos you have twice, old screenshots, receipts and memes.", "/cleanup"),
                task("edits", len(S.edits_waiting(d)), "photo", "Write changes to files", "Dates, places and captions not in your photo files yet.", "/edits")])]
        upd = ""
        if changes:  # any change, not only answers about faces: so it doesn't promise anything
            upd = (f'<div class="tupd"><div><b>Update groups</b><div class="muted">{changes:,} change{"s" if changes != 1 else ""} since the last update'
                   + (f" ({escape(last)})" if last else "") + '. Sorts the faces you haven’t confirmed again.</div></div><button onclick="updateGroups()">Update groups…</button></div>')
        # a new library: names first. Tested by hiding all names (evaluate, "effort"): naming the 25 biggest groups put 91% of the
        # faces under the right name; 25 answers to Same person? about groups without a name put none there
        first = bool(big and sum(1 for r in people if r["name"]) < 20)
        data = {"first": first, "lib": lib_tag(d), "name": [r["cover"] for r in U["name"][:5] if r.get("cover")], "strangers": [r["cover"] for r in U["likely"][:5] if r.get("cover")]}
        left = [(t, "".join(h for h, n in l if n != 0)) for t, l in secs]
        done_ = [h for _, l in secs for h, n in l if n == 0]
        body = ('<h1>Review</h1>' + S.missing_note(d) + new_photos_note(d) + '<div id="tnext" class="tnext"><i class="wait"></i></div>'
                + "".join(f'<section class="tsec"{"" if h else " hidden"}><h2 class="toth">{t}</h2><div class="tasks">{h}</div>{upd if t == "People" else ""}</section>' for t, h in left)
                + f'<details id="tdone" class="tdone"{"" if done_ else " hidden"}><summary>Completed tasks ({len(done_)})</summary><div class="tasks">{"".join(done_)}</div></details>'
                + f'<script type="application/json" id="todod">{json.dumps(data)}</script><script>todoCounts()</script>')
        return page("Review", body, "todo")

    # ---- Folders: what's scanned, add folders, scan for new photos (in the background, one at a time)
    JOB = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "folders": []}
    job_lock = threading.Lock()

    def addf_html():
        """Adding a photo folder: "Choose a folder…" (the system's folder window), or type its path."""
        pick = can_pick_folder()
        return ('<div class="addf">'
                + (f'<button class="pri" onclick="pickFolder(this)">{ic("folder", 16)}Choose a folder…</button>' if pick else "")
                + '<input type="text" id="newfolder" placeholder="'
                + ("Or type its path, for example D:\\Photos" if pick else "Add a folder, for example D:\\Photos")
                + f'" autocomplete="off" spellcheck="false" onkeydown="if(event.key===\'Enter\')addFolder()">'
                f'<button{"" if pick else " class=pri"} onclick="addFolder()">{ic("plus", 16)}Add and scan</button></div>')

    JUDGED = {}  # kept between calls: what doesn't change with every answer

    def unnamed(d):
        """The groups without a name as the Unnamed people page has them: {"likely", "unsure", "name", "all"}.
        What you said yourself comes first (mark 1: "I know them", 2: "later"), then Whoto's guess (strangers.py)."""
        def make():
            people = memo("people", lambda: people_summary(d))
            rows = [r for r in people if not r["name"]]
            named = {r["id"]: r["name"] for r in people if r["name"]}
            with jlock:
                J = judge(d, face_data(d), state(d)[0], set(named), {r["id"]: r["nd"] for r in rows}, JUDGED)
            out = {"likely": [], "unsure": [], "name": [], "all": []}
            for r in rows:
                j = J.get(r["id"]) or {"score": 0.0, "like": None, "kind": "unsure", "why": {}}
                r = {**r, **j, "names": named}
                out["all"].append(r)
                out["name" if r["mark"] == 1 else "unsure" if r["mark"] == 2 else {"stranger": "likely", "known": "name", "unsure": "unsure"}[r["kind"]]].append(r)
            return out
        return memo("unnamed", make)
    jlock = threading.Lock()

    I18N_SCRIPT = {}

    @app.route("/i18n/<code>.js")
    def i18n_js(code):
        """The script that translates the pages, with one language's text (lang/<code>.json)."""
        if code not in LANGS:
            abort(404)
        if code not in I18N_SCRIPT:
            L = LANGS[code]
            how = {k: L[k] for k in ("html", "locale", "months", "months_short", "weekdays", "list", "wrap")}
            I18N_SCRIPT[code] = ("const I18N_D=" + json.dumps(L["text"], ensure_ascii=False) + ";\nconst I18N_L="
                                 + json.dumps({"code": code, **how}, ensure_ascii=False) + ";\n" + I18N_JS)
        return Response(I18N_SCRIPT[code], mimetype="application/javascript",
                        headers={"Cache-Control": "max-age=31536000, immutable"})

    I18N_V = {c: hashlib.md5((json.dumps(L, sort_keys=True) + I18N_JS).encode()).hexdigest()[:10] for c, L in LANGS.items()}

    def lang():
        la = request.cookies.get("lang")
        la = la if la in LANGS else "en"
        LAST_LANG["v"] = la
        return la

    LAST_LANG = {"v": "en"}            # of the last page shown, for messages outside the pages
    OWN_WINDOW = {"up": None}          # Whoto runs in its own window (see desktop.py): what brings it to the front

    def say(text):
        """A sentence in the language of the pages."""
        la = LAST_LANG["v"]
        return LANGS[la]["text"].get(text, text) if la in LANGS else text

    def theme():
        t = request.cookies.get("theme")
        return t if t in ("light", "dark") else "auto"

    CSS_T = {"auto": CSS + ":root{color-scheme:light dark}",
             "dark": CSS.replace("@media (prefers-color-scheme:dark)", "@media all") + ":root{color-scheme:dark}",
             "light": CSS.replace("@media (prefers-color-scheme:dark)", "@media not all") + ":root{color-scheme:light}"}

    # ---- actions
    def body():
        b = request.get_json(force=True, silent=True)
        return b if isinstance(b, dict) else {}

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
                "persons": [list(r) for r in _in(d, "SELECT id, name, locked, cover, fav, sex, no_year, mark FROM persons WHERE id IN (?)", ps)],
                "faces": list(fr.values()), "not_same": sorted(ns),
                "relations": sorted({tuple(r) for q in ("a", "b") for r in _in(d, f"SELECT a, b, base FROM relations WHERE {q} IN (?)", ps)}),
                "relation_no": sorted({tuple(r) for q in ("a", "b") for r in _in(d, f"SELECT a, b, base FROM relation_no WHERE {q} IN (?)", ps)}),
                "smart": about_people(d, ps) if ps else [],
                "max_pid": d.execute("SELECT IFNULL(MAX(id), 0) FROM persons").fetchone()[0]}

    def done(d, snap, label, **resp):
        """Save the undo step and commit the action."""
        snap["created"] = [r[0] for r in d.execute("SELECT id FROM persons WHERE id>?", (snap["max_pid"],))]
        step = d.execute("INSERT INTO undo(time, label, data) VALUES(?,?,?)",
                         (time.strftime("%Y-%m-%d %H:%M"), label, json.dumps(snap))).lastrowid
        d.execute("DELETE FROM undo WHERE id <= (SELECT MAX(id) FROM undo) - 50")  # keep the last 50
        d.commit()
        return jsonify(ok=True, label=label, step=f"{step}|{label}", **resp)

    def lib_tag(d):
        """What tells this library from another one, for what the browser remembers."""
        return memo("lib_tag", lambda: d.execute("SELECT v FROM meta WHERE k='library_id'").fetchone()[0])

    def pname(d, pid):
        r = d.execute("SELECT name FROM persons WHERE id=?", (pid,)).fetchone()
        return (r and r["name"]) or "a group"

    def nfaces(ids):
        return f"{len(ids)} face{'s' if len(ids) != 1 else ''}"

    def auto_scan():
        """New photos, found automatically: a little after the start, then once a day (Settings → New photos), the
        folders are searched for new or changed photos and their faces read. They're grouped at the next Update groups
        (so Undo keeps working); what was found is noted for People and Review."""
        time.sleep(60)
        while True:
            con, mine = None, False  # mine: this scan is what's running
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
                    mine = not busy
                    if mine:
                        def prog(text, done_, total):
                            JOB.update(text=text, done=done_, total=total)
                        info = {}
                        found, scanned, nf, _ = scan_folders(con, roots, models_dir, progress=prog, stop=lambda: JOB["stop"], info=info)
                        con.execute("INSERT OR REPLACE INTO meta VALUES('autoscan_last', ?)", (str(time.time()),))
                        if scanned:
                            old = con.execute("SELECT v FROM meta WHERE k='autoscan_new'").fetchone()
                            o = json.loads(old[0]) if old else {"photos": 0, "faces": 0}
                            con.execute("INSERT OR REPLACE INTO meta VALUES('autoscan_new', ?)", (json.dumps(
                                {"time": time.strftime("%Y-%m-%d %H:%M"), "photos": o["photos"] + scanned,
                                 "faces": o["faces"] + nf}),))
                        con.commit()
                        JOB.update(state="done", text=(f"Looked for new photos: {scanned:,} new or changed, {nf:,} new faces"
                                                       + ". Update groups (on Review) sorts the new faces." if scanned
                                                       else f"Looked for new photos: nothing new in {found:,} photos.") + scan_notes(info))
                        mine = False
                        if scanned:
                            places_start()
            except Exception as e:
                print(f"Couldn't look for new photos: {e}", flush=True)
                if mine:  # else Whoto would say it's busy until it's started again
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

    # ---- Places: where photos were taken (read in the background; the map itself comes from OpenStreetMap)
    PLACES = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "key": None}
    places_dir = APP_DIR / "places"

    def places_key(con):
        """Changes when there may be locations to read: new photos, or ones whose file changed."""
        return [*con.execute("SELECT COUNT(*), IFNULL(MAX(id), 0) FROM photos").fetchone(),
                (con.execute("SELECT v FROM meta WHERE k='photos_version'").fetchone() or [0])[0]]

    def run_places(key):
        con = connect_db(db_path)
        try:
            def prog(text, done, total):
                PLACES.update(text=text, done=done, total=total)
            read_locations(con, places_dir, prog, lambda: PLACES["stop"])
            read_own_dates(con, prog, lambda: PLACES["stop"])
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
                                   "WHERE g.photo_id IS NULL AND p.missing_since IS NULL) OR EXISTS(SELECT 1 FROM photo_gps WHERE lat IS NOT NULL "
                                   f"AND place IS NULL) OR EXISTS(SELECT 1 FROM photos WHERE {OWN_TODO})").fetchone()[0]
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

    @app.errorhandler(Exception)
    def went_wrong(e):
        """An error in Whoto itself: a button says so (without an answer it would just do nothing), and the log has the rest."""
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return e
        print(f"{request.method} {request.path}\n" + "".join(traceback.format_exception(e)), flush=True)
        text = f"Something went wrong: {type(e).__name__}."
        return (jsonify(error=text), 500) if request.path.startswith("/api/") else (text, 500)

    def warm():
        """Right after the start, in the background: what Review and People need, so they open at once."""
        try:
            with closing(connect_db(db_path)) as d:
                if d.execute("SELECT 1 FROM faces LIMIT 1").fetchone():
                    memo("people", lambda: people_summary(d))
                    photo_order(d)
                    S.todo_check(d)
                    unnamed(d)
                    S.ask_about(d)
        except Exception as e:  # the pages work it out themselves then
            print(f"Couldn't prepare the pages: {type(e).__name__}: {e}", flush=True)

    S = SimpleNamespace(**locals())
    return S
