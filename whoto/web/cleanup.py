"""Clean up: what you may not need twice, or not any more. The same photo twice (copies.py), several shots of one moment (moments.py),
and screenshots, receipts and memes (kinds.py). Everything goes to Trash, never straight off the disk, and names, dates and places move to the photo you keep."""

import os
import threading

from .. import metadata
from ..copies import copy_sets, find_copies, unchanged, why_kept
from ..db import bump_photos_version, connect_db
from ..kinds import KINDS, guess_kinds
from ..look import LookError
from ..moments import find_moments, keep_photos, moments
from ..paths import same_file, shown_path
from ..places import nice_date
from ..quality import BLUR_TODO, judge_moments, measure_blur, measure_moments, possibly_blurry
from .icons import ic

HOW = {"same": "Identical file", "small": "Smaller", "again": "Saved again"}
TABS = {"all": "All", "same": "Identical files", "small": "Smaller", "again": "Saved again"}
KIND_CARDS = (("screenshot", "Screenshots"), ("receipt", "Receipts and bills"), ("meme", "Memes and greeting cards"))
PER = 40
SHOW = {"all": "All", "burst": "Bursts", "near": "Similar photos", "blur": "Much blurrier ones"}  # the tabs of Similar photos


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    import time
    from flask import jsonify, request
    from markupsafe import escape
    _in, body, db, db_path, done, JOB = S._in, S.body, S.db, S.db_path, S.done, S.JOB
    memo, models_dir, page, snapshot = S.memo, S.models_dir, S.page, S.snapshot
    COPIES = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False}
    S.COPIES = COPIES
    lock = threading.Lock()
    photos = lambda n: f"{n:,} photo{'s' if n != 1 else ''}"
    size = lambda b: f"{b / 1e9:.1f} GB" if b >= 1e9 else f"{max(b / 1e6, 1):.0f} MB" if b else "0 MB"

    def sets(d):
        return memo("copy_sets", lambda: copy_sets(d, S.protected(d)))

    def alike(d, show="all"):
        """The groups of similar photos (all, or only one sort)."""
        l = memo("moments", lambda: moments(d, sets(d)))
        if show == "blur":
            return [g for g, j in zip(l, judged(d)[0]) if j and j["blurry"]]
        return l if show == "all" else [g for g in l if g["burst"] == (show == "burst")]

    def judged(d):
        """What quality.py says about each group of alike(d), and the names of people."""
        return memo("judged", lambda: judge_moments(d, alike(d)))

    def blurry(d):
        """Photos that are possibly blurry and have no sharper one next to them. Not the protected ones, nor what isn't really a photo."""
        def make():
            ids = possibly_blurry(d) - S.protected(d) - {r["id"] for g in alike(d) for r in g["photos"]}
            f = S.Filter(d, [])
            return ids.intersection(f.ids[S.kinds(d, f.ids)[0] == KINDS.index("photo")].tolist()) if ids else ids
        return memo("blurry", make)
    S.blurry = blurry

    def of_kind(d, how):
        """The sets with only the copies of one sort (all: every one)."""
        out = [(k, [x for x in e if how == "all" or x[1] == how]) for k, e in sets(d)]
        return [s for s in out if s[1]]

    def may_go(d):
        """What could go, as Whoto suggests it: ({"same" | "small" | "again" | "burst" | "near" | "blur": photo ids}, the photos that stay
        whatever else is suggested). Of every group at least one stays: the best one, those with people who aren't in it, and all
        that are protected. Everything that says how much space there is to win counts these."""
        def make():
            prot, stay = S.protected(d), set()
            go = {k: [] for k in ("same", "small", "again", "burst", "near", "blur")}
            for keep, extra in sets(d):
                stay.add(keep["id"])
                for r, how in extra:
                    if r["id"] in prot:
                        stay.add(r["id"])
                    else:
                        go[how].append(r["id"])
            for g, j in zip(alike(d), judged(d)[0]):
                ids = [r["id"] for r in g["photos"]]
                best = {j["best"], *j["also"]} if j and j["best"] else {max(g["photos"], key=lambda r: r["size"] or 0)["id"]}
                best |= prot.intersection(ids)
                stay |= best
                go["burst" if g["burst"] else "near"] += [i for i in ids if i not in best]
                go["blur"] += [i for i in (j["blurry"] if j else ()) if i not in best]
            return go, stay
        return memo("may_go", make)

    def sizes(d):
        return memo("sizes", lambda: dict(d.execute("SELECT id, size FROM photos WHERE missing_since IS NULL").fetchall()))

    def space(d, ids):
        """Bytes of these photos, each counted once."""
        return sum(sizes(d).get(i) or 0 for i in set(ids))

    def put_back(d):
        """Changes when a backup was put back: what was marked before isn't about these photos any more."""
        r = d.execute("SELECT v FROM meta WHERE k='put_back'").fetchone()
        return f".{r[0]}" if r else ""

    def versions(d, ids):
        """{photo: (its file as Whoto knows it, 1: a favourite + 2: in an album)}: a mark for Trash only counts while these are the same."""
        star, alb = S.starred(d), S.in_albums(d)
        return {r[0]: (f"{r[1]}-{r[2]}", (r[0] in star) + 2 * (r[0] in alb)) for r in _in(d, "SELECT id, size, mtime FROM photos WHERE id IN (?)", ids)}

    def still(mark, now, team):
        """What you marked, if it still counts (clGet in cleanup.js says the same): "keep", "out" or None. mark: "keep", or ["out", its file then,
        favourite or in an album then, "the photos of the group then"]. Not when the file changed, it became a favourite or came into an
        album, or the group is mostly another one."""
        if mark == "keep" or isinstance(mark, list) and mark[:1] == ["keep"]:
            return "keep"
        try:
            how, v, p, then = mark
            then = {int(i) for i in then.split(",")}
            return "out" if how == "out" and v == now[0] and not now[1] & ~int(p) and 2 * len(then & set(team)) > len(then | set(team)) else None
        except (AttributeError, TypeError, ValueError):
            return None

    def save_line(d, ids):
        """Above the photos: what could be won here, what's marked on this page (cleanup.js), and what waits in Trash. data-lib: what
        you marked is remembered for this library."""
        waiting = S.in_trash(d)
        return (f'<div class="clsave" data-lib="{S.lib_tag(d)}{put_back(d)}"><span><span class="muted">Could be freed:</span> <b class="notr">{size(space(d, ids))}</b></span>'
                '<span><span class="muted">Marked on this page:</span> <b class="notr" id="clsel">0 MB</b></span>'
                + (f'<a href="/trash"><span class="muted">In Trash:</span> <b class="notr">{size(sum(r["size"] or 0 for r in waiting))}</b></a>' if waiting else "")
                + '<button type="button" id="clreset" class="sm" onclick="clReset()" title="Forget what you marked on this page: Whoto’s suggestions come back" hidden>Reset selections</button></div>')

    def why_stays(d, i):
        n = len(S.albums_of(d, i)) if i in S.protected(d) else 0
        return ('<div class="clprot">★ <span>In your Favourites</span></div>' if i in S.starred(d) else "") + (
            f'<div class="clprot">{ic("albums", 14)}<span>In {f"{n} albums" if n > 1 else "an album"}</span></div>' if n else "")

    def looked(d):
        """The photos when copies were last looked for: (how many, the newest, 1: whole files were compared)."""
        r = d.execute("SELECT v FROM meta WHERE k='copies_seen'").fetchone()
        r = tuple(int(x) for x in r[0].split(",")) if r else ()
        return r if len(r) == 3 else None  # older versions only compared parts of the files: that has to be done again

    def now(d):
        return (*d.execute("SELECT COUNT(*), IFNULL(MAX(id), 0) FROM photos").fetchone(), 1)

    def run(blur=False):
        d = connect_db(db_path)
        try:
            def tell(text, n, total):
                COPIES.update(text=text, done=n, total=total)
                while JOB["state"] == "running" and not COPIES["stop"]:  # a scan goes first
                    COPIES["text"] = "Waiting for the scan to finish …"
                    time.sleep(1)
            seen, kinds = now(d), {}
            tell("Starting …", 0, 0)
            if blur:
                whole = measure_blur(d, tell, lambda: COPIES["stop"])
                COPIES.update(state="done" if whole else "stopped", text="Looked for blurry photos" if whole else "Stopped looking for blurry photos")
                return
            try:
                if S.look_on(d):
                    ids, k = guess_kinds(d, db_path, models_dir)
                    kinds = {i: KINDS[x] for i, x in zip(ids.tolist(), k.tolist()) if x}
            except (LookError, OSError):
                pass
            whole = find_copies(d, db_path, kinds, tell, lambda: COPIES["stop"])
            if whole:
                COPIES.update(text="Looking for similar photos …")
                find_moments(d, db_path, kinds)
                d.execute("INSERT OR REPLACE INTO meta VALUES('copies_seen', ?)", (",".join(map(str, seen)),))
                d.execute("INSERT OR REPLACE INTO meta VALUES('moments_seen', '1')")
                d.commit()  # the groups can be looked through from here on
                whole = measure_moments(d, tell, lambda: COPIES["stop"])
            n = sum(len(e) for _, e in copy_sets(d))
            COPIES.update(state="done" if whole else "stopped", text=f"Found {n:,} extra {'copy' if n == 1 else 'copies'}" if whole else "Stopped looking for copies")
        except Exception as e:
            COPIES.update(state="error", text=f"Looking for {'blurry photos' if blur else 'copies'} stopped: {type(e).__name__}: {e}")
        finally:
            d.close()

    @app.post("/api/cleanup/find")
    def cleanup_find():
        with lock:
            if COPIES["state"] == "running":
                return jsonify(ok=True)
            COPIES.update(state="running", text="Starting …", done=0, total=0, stop=False)
        threading.Thread(target=run, args=(body().get("blur") is True,), daemon=True).start()
        return jsonify(ok=True)

    @app.route("/api/cleanup/status")
    def cleanup_status():
        return jsonify({k: v for k, v in COPIES.items() if k != "stop"})

    @app.post("/api/cleanup/stop")
    def cleanup_stop():
        COPIES["stop"] = True
        return jsonify(ok=True)

    @app.post("/api/cleanup/fine")
    def cleanup_fine():
        """These possibly blurry photos are fine: not asked about again."""
        d = db()
        snap = snapshot(d, (), with_faces=False)
        snap["kept"] = keep_photos(d, sorted({int(i) for i in body().get("ids", [])}))
        return done(d, snap, f"Kept {photos(len(snap['kept']))}") if snap["kept"] else jsonify(error="Nothing changed.")

    def carry(d, plan):
        """What the kept photos take over from their copies: ([(face, person)], [(photo, what to change)]). Names you confirmed, for faces
        at the same place in the picture; and a caption, date or place the kept photo doesn't have."""
        want = {i for k, e in plan for i in (k, *e)}
        faces, info, edits = {}, {}, {}
        for r in _in(d, "SELECT id, photo_id, x1, y1, x2, y2, person_id, pinned FROM faces WHERE photo_id IN (?)", want):
            faces.setdefault(r[1], []).append(tuple(r))
        for r in _in(d, "SELECT p.id, p.taken, p.own_date, g.lat, g.lon, g.place FROM photos p LEFT JOIN photo_gps g ON g.photo_id=p.id WHERE p.id IN (?)", want):
            info[r[0]] = tuple(r)[1:]
        for r in _in(d, "SELECT photo_id, taken, prec, place_set, caption FROM photo_edits WHERE photo_id IN (?)", want):
            edits[r[0]] = tuple(r)[1:]
        names, change, none = {}, [], (None, "", 0, None)
        for k, extra in plan:
            kw, mine = {}, edits.get(k, none)
            for e in extra:
                for f in faces.get(e, ()):
                    if not (f[7] and f[6]):
                        continue
                    near = min(faces.get(k, ()), key=lambda g: max(abs(a - b) for a, b in zip(f[2:6], g[2:6])), default=None)
                    if near and not near[7] and max(abs(a - b) for a, b in zip(f[2:6], near[2:6])) < .03:
                        names.setdefault(near[0], f[6])
                (taken, own, lat, lon, place), (t, prec, _, cap) = info[e], edits.get(e, none)
                if cap and not mine[3]:
                    kw.setdefault("caption", cap)
                if mine[0] is None and "date" not in kw and taken and (t or own == 1) and info[k][1] == 0:
                    kw.update(date=taken, prec=prec or "")
                if not mine[2] and info[k][2] is None and lat is not None:
                    kw.setdefault("place", (lat, lon, place))
            if kw:
                change.append((k, kw))
        return list(names.items()), change

    def on_disk(d, ids):
        """Those of these photos whose file is there now, and still the one Whoto knows: only they can be the ones that stay."""
        out = set()
        for i, path, size, mtime in _in(d, "SELECT id, path, size, mtime FROM photos WHERE id IN (?)", ids):
            try:
                if os.path.isfile(path) and unchanged(os.stat(path), size, mtime):
                    out.add(i)
            except OSError:
                pass
        return out

    ONE_FILE = "This is one file that’s in Whoto twice. Deleting one would delete both, so nothing was moved."

    def one_file(d, keep, out):
        """Those of out that are the very same file on the disk as one of keep: without it, the one that stays would be gone too."""
        at = {r[0]: (r[1], r[2]) for r in _in(d, "SELECT id, path, size FROM photos WHERE id IN (?)", {*keep, *out})}
        return {i for i in out if any(at[i][1] == at[k][1] and same_file(at[i][0], at[k][0]) for k in keep)}

    def alone(d):
        """From here on nobody else changes the library, until this is saved (or fails: then nothing is). So what's checked is still true
        when the photos move."""
        d.execute("BEGIN IMMEDIATE")

    def to_trash(d, ids):
        when = time.strftime("%Y-%m-%d %H:%M:%S")
        d.executemany("UPDATE photos SET trashed=?, missing_since=? WHERE id=?", [(when, when, i) for i in ids])

    @app.post("/api/cleanup/similar")
    def cleanup_similar():
        """One group of similar photos, as you decided: keep, trash (their ids, together the whole group). Nothing is taken over from
        one to the other: they're different photos."""
        d, b = db(), body()
        keep, out = ({int(i) for i in b.get(k, [])} for k in ("keep", "trash"))
        if not keep:
            return jsonify(error="One of them has to stay. Choose another one to keep first.")
        alike(d)  # (worked out before the others have to wait)
        alone(d)
        if keep & out or not any({r["id"] for r in g["photos"]} == keep | out for g in alike(d)):
            return jsonify(error="These photos changed since the page loaded. Reload the page.")
        if out and not on_disk(d, keep):
            return jsonify(error="The files to keep can’t be found right now, or they changed. Is their drive connected? If it is, scan again.")
        if out - on_disk(d, out):
            return jsonify(error="Some of these files can’t be found right now, or they changed. Is their drive connected? If it is, scan again.")
        if one_file(d, keep, out):
            return jsonify(error=ONE_FILE)
        if out and (ask := S.ask_first(d, out)):
            return ask
        snap = snapshot(d, (), with_faces=False)
        snap["kept"] = keep_photos(d, sorted(keep))
        if out:
            snap["trash"] = [[i, None] for i in sorted(out)]
            bump_photos_version(d)
            to_trash(d, sorted(out))
        return done(d, snap, f"Moved {photos(len(out))} to Trash" if out else f"Kept {photos(len(keep))}")

    @app.post("/api/cleanup/trash")
    def cleanup_trash():
        """sets: [[the photo to keep, …], [its copies for Trash, …]], as chosen on the page. Or how: "same" and expect: every identical
        file, on all pages. Only those can go without looking at each (their whole contents were compared), never a protected one,
        and mine ({photo: what you marked yourself, as in still()}) comes first."""
        d, b = db(), body()
        may_go(d)  # (worked out before the others have to wait)
        alone(d)
        known, told, homes = {}, set(), set()  # told: the photos something was said about; homes: their groups
        for k, e in sets(d):
            for i in (k["id"], *(r["id"] for r, _ in e)):
                known[i] = k["id"]
        plan = []
        for keep, extra in b.get("sets", []):
            keep, extra = (list(dict.fromkeys(int(i) for i in l)) for l in (keep, extra))
            home = {known.get(i) for i in keep + extra}
            if len(home) != 1 or None in home or not keep or set(keep) & set(extra):
                return jsonify(error="These photos changed since the page loaded. Reload the page.")
            if home & homes or told & {*keep, *extra}:  # each may keep another one, and together they'd take them all
                return jsonify(error="These photos changed since the page loaded. Reload the page.")
            homes |= home
            told |= {*keep, *extra}
            if extra:
                plan.append((keep, extra))
        if b.get("how"):
            auto, prot = set(may_go(d)[0]["same"]), S.protected(d)
            if b["how"] != "same" or plan or len(auto) != int(b.get("expect", -1)):
                return jsonify(error="These photos changed since the page loaded. Reload the page.")
            mine, team_of = {int(i): v for i, v in (b.get("mine") or {}).items()}, {k["id"]: [k["id"], *(r["id"] for r, _ in e)] for k, e in sets(d)}
            at = versions(d, {i for i in mine if i in known})
            mine = {i: v for i in at if (v := still(mine[i], at[i], team_of[known[i]]))}
            for k, e in of_kind(d, "same"):
                team = [k["id"], *(r["id"] for r, _ in e)]
                out = [i for i in team if i not in prot and mine.get(i, "out" if i in auto else "keep") == "out"]
                keep = [i for i in team if i not in out] or [k["id"]]  # never all of them
                plan.append((keep, [i for i in out if i not in keep]))
        elif ask := S.ask_first(d, [i for _, e in plan for i in e]):
            return ask
        good = on_disk(d, {i for k, e in plan for i in (*k, *e)})
        there = [([i for i in k if i in good], [i for i in e if i in good]) for k, e in plan]
        twice = [one_file(d, k, e) for k, e in there]
        ok = [(k[0], left) for (k, e), t in zip(there, twice) if k and (left := [i for i in e if i not in t])]  # never the last one
        lost = sum(len(e) for _, e in plan) - sum(len(e) for _, e in ok)
        ids = [i for _, e in ok for i in e]
        if not ids and any(twice):
            return jsonify(error=ONE_FILE)
        if not ids:
            return jsonify(error="The files to keep can’t be found right now, or they changed. Is their drive connected? If it is, scan again." if lost else "Nothing is marked for Trash.")
        names, change = carry(d, ok)
        snap = snapshot(d, (), [f for f, _ in names])
        snap["trash"] = [[i, None] for i in ids]
        d.executemany("UPDATE faces SET person_id=?, pinned=1, auto=0, not_person=NULL WHERE id=?", [(p, f) for f, p in names])
        snap["meta"] = [x for k, kw in change for x in metadata.change(d, [k], **kw)[0]]
        bump_photos_version(d)
        to_trash(d, ids)
        return done(d, snap, f"Moved {photos(len(ids))} to Trash", lost=lost)

    @app.post("/api/cleanup/apart")
    def cleanup_apart():
        """These aren't copies of each other: not asked again."""
        d, ids = db(), sorted({int(i) for i in body().get("ids", [])})[:200]
        pairs = [[a, b] for n, a in enumerate(ids) for b in ids[n + 1:]]
        new = [p for p in pairs if not d.execute("SELECT 1 FROM not_copies WHERE a=? AND b=?", p).fetchone()]
        if not new:
            return jsonify(error="Nothing changed.")
        snap = snapshot(d, (), with_faces=False)
        snap["apart"] = new
        d.executemany("INSERT OR IGNORE INTO not_copies(a, b) SELECT p.id, q.id FROM photos p, photos q WHERE p.id=? AND q.id=?", new)
        return done(d, snap, f"Not copies: {photos(len(ids))}")

    def job_box():
        return ('<div id="cljob" class="scanjob"><div class="sjtext">Starting …</div><div class="prog"><i></i></div>'
                '<button class="sjstop" onclick="apiq(\'/api/cleanup/stop\',{})">Stop</button></div>' if COPIES["state"] == "running" else "")

    def overview(d):
        """What there is to look through: [(title, [(icon, name, address, photos, those that could go)])]."""
        go, stay = may_go(d)
        f = S.Filter(d, [])
        kinds, on = S.kinds(d, f.ids)
        of = {k: f.ids[kinds == KINDS.index(k)].tolist() for k, _ in KIND_CARDS}
        free = lambda ids: [i for i in ids if i not in S.protected(d) and i not in stay]
        row = lambda icon, name, url, ids, n=None: (icon, name, url, len(ids) if n is None else n, ids)
        near = [(name, f"/cleanup/similar?show={k}", sum(len(g["photos"]) for g in alike(d, k)), go[k]) for k, name in (("burst", "Bursts"), ("near", "Similar photos"))]
        return [("The same photo twice", [row("copy", TABS[t] if t != "small" else "Smaller copies", f"/cleanup/copies?show={t}", go[t], sum(len(e) for _, e in of_kind(d, t))) for t in ("same", "small", "again")]),
                ("Several of one moment", [row("image", name, url, ids, n) for name, url, n, ids in near]),
                ("Blurry photos", [row("image", "Much blurrier than a similar photo", "/cleanup/similar?show=blur", go["blur"]),
                                   row("image", "Possibly blurry", "/photos?blur=1", [], len(blurry(d)))]),
                ("Other", [row("image", name, f"/photos?kind={k}", free(of[k]), len(of[k])) for k, name in KIND_CARDS] if on is not None or any(of.values()) else [])]

    def tags(at, i):
        return f' data-v="{at[i][0]}" data-p="{at[i][1]}"' if i in at else ""

    group_ids = lambda ids: f' data-g="{",".join(str(i) for i in sorted(ids))}"'

    def cell(d, r, j, names, at):
        """One of several similar photos. j: what quality.py says about the group; at: versions()."""
        i, note = r["id"], ""
        if j and i == j["best"]:
            note = f'<div class="clbest"><b>★ Recommended</b>{"".join(f"<span>{w}</span>" for w in j["why"])}</div>'
        elif j and i in j["also"]:
            who = escape(names[j["also"][i]])
            note = f'<div class="clbest"><span data-t="{{x}} isn’t in the recommended one" data-x="{who}">{who} isn’t in the recommended one</span></div>'
        elif j and i in j["blurry"]:
            note = '<div class="clblur">Much blurrier than the sharpest one</div>'
        note += why_stays(d, i)
        pick = ' data-pick="1"' if j and (i == j["best"] or i in j["also"]) or i in S.protected(d) else ""
        best = ' data-best="1"' if j and i == j["best"] else ""
        dims = f'{r["width"]:,} × {r["height"]:,}' if r["width"] and r["height"] else ""
        return (f'<div class="clc keep" data-id="{i}" data-size="{r["size"] or 0}" data-side="{max(r["width"] or 0, r["height"] or 0)}" data-star="{int(i in S.starred(d))}"{tags(at, i)}{pick}{best}>'
                f'<a href="/photo/{i}" data-view="{i}"><img loading="lazy" src="/thumb/{i}.jpg" alt=""></a>{note}'
                f'<button type="button" class="clt" onclick="clTog(this)" aria-pressed="false"><span class="k">{ic("shield", 14)}Keep</span><span class="o">{ic("trash", 14)}Trash</span></button>'
                f'<div class="clw"><span class="notr">{dims} · {(r["size"] or 0) / 1e6:.1f} MB</span></div></div>')

    def when(g):
        r, s, k = g["photos"][0], g["seconds"], len(g["photos"])
        place = next((x["place"] for x in g["photos"] if x["lat"] is not None and x["place"]), "")
        took = f"{k} photos in the same second" if not s else f"{k} photos in {s} second{'s' if s != 1 else ''}" if s < 120 else f"{k} photos in {round(s / 60)} minutes"
        return (f'<div class="clh"><b>{escape(nice_date(r["taken"]))}</b>' + (f'<span class="muted notr">{escape(place)}</span>' if place else "") + f'<span class="muted">{took}</span></div>')

    def decide(j, more=""):
        """The buttons under a group."""
        return ('<div class="cla"><button class="clgo danger" onclick="clSim(this)"></button><button onclick="clSim(this,1)" title="Whoto won’t ask about them again">Keep all</button>' + more
                + (f'<button onclick="clPick(this)" title="Marks the others for Trash. Nothing is moved yet">{"Mark all but the recommended ones" if j["also"] else "Mark all but the recommended one"}</button>' if j and j["best"] else "") +
                '<span class="clsum muted"></span></div>')

    @app.route("/cleanup/compare")
    def cleanup_compare():
        """One group of similar photos, two at a time and as big as they fit (compare.js). g: a photo of the group."""
        d, a = db(), request.args
        show = a.get("show") if a.get("show") in SHOW else "all"
        l, more = alike(d, show), "" if show == "all" else f"&show={show}"
        back = "/cleanup/similar" + ("" if show == "all" else f"?show={show}")
        if not l:
            return page("Compare", f'<h1>Similar photos</h1><p class="muted">Nothing to look through. 🎉</p><a class="btn" href="{back}">Similar photos</a>', "cleansimilar")
        g = a.get("g", 0, type=int)
        at = next((n for n, x in enumerate(l) if any(r["id"] == g for r in x["photos"])), 0)
        url = lambda n: f'/cleanup/compare?g={l[n]["photos"][0]["id"]}{more}' if 0 <= n < len(l) else ""
        go = lambda n, sign, t: f'<a class="btn icb" href="{url(n)}" title="{t}" aria-label="{t}">{sign}</a>' if url(n) else f'<span class="btn icb off">{sign}</span>'
        told, names = judge_moments(d, [l[at]])
        ids = [r["id"] for r in l[at]["photos"]]
        vs = versions(d, ids)
        strip = "".join(cell(d, r, told[0], names, vs) for r in l[at]["photos"])
        return page("Compare", f'<div class="cmph"><a class="crumb" href="{back}">‹ Similar photos</a><b>Group {at + 1:,} of {len(l):,}</b>{go(at - 1, "‹", "Previous group")}{go(at + 1, "›", "Next group")}{when(l[at])}'
                    '<span class="cmpz_"><label><input type="checkbox" id="cmpsync" onchange="cmpSync(this.checked)"><span>Zoom both together</span></label><button onclick="cmpSwap()" title="The left photo to the right, and the right one to the left (X)">Swap sides</button><button onclick="cmpFit()">Fit</button><button onclick="cmpFull()">100%</button></span></div>'
                    f'<section class="clset near cmp"{group_ids(ids)} data-next="{escape(url(at + 1))}" data-back="{back}" data-at="{l[at]["photos"][0]["id"]}" data-show="{show}"><div class="cmp2" id="cmp2"></div>'
                    f'<div class="clr">{strip}</div>{decide(told[0], """<button onclick="cmpSkip()" title="Decide later (S)">Skip</button>""")}</section>{save_line(d, [])}<script>clCount()</script>', "todo")

    @app.route("/cleanup/similar")
    def cleanup_similar_page():
        d = db()
        show = request.args.get("show") if request.args.get("show") in SHOW else "all"
        l = alike(d, show)
        total, per = len(l), PER // 2
        pg = min(max(1, request.args.get("page", 1, type=int)), max(1, -(-total // per)))
        n = {t: len(alike(d, t)) for t in SHOW if t != "blur" or t == show}  # (without a number elsewhere: that means looking at every group again after each answer)
        tabs = '<div class="tabs">' + "".join(f'<a href="/cleanup/similar{"" if t == "all" else f"?show={t}"}" class="{"on" if t == show else ""}">{name}{f""" <span class="muted">{n[t]:,}</span>""" if t in n else ""}</a>'
                                              for t, name in SHOW.items() if n.get(t, 1) or t in ("all", show)) + "</div>"
        head = (f'<h1>Similar photos</h1>{tabs}<p class="muted"><span>Several shots of the same moment. Click Keep or Trash on each photo, then decide about the group.</span> '
                '<span>Whoto never moves any of them on its own.</span></p>')
        if not l:
            return page("Similar photos", head + '<p class="muted">Nothing to look through. 🎉</p>', "cleansimilar")

        go = may_go(d)[0]
        head += save_line(d, go["blur"] if show == "blur" else [i for k in ("burst", "near") if show in ("all", k) for i in go[k]])
        head += f'<p><a class="btn pri" href="/cleanup/compare{"" if show == "all" else f"?show={show}"}" onclick="return cmpResume(this,\'{show}\')">Compare side by side</a></p>'
        some = l[(pg - 1) * per:pg * per]
        told, names = judge_moments(d, some)
        vs = versions(d, {r["id"] for g in some for r in g["photos"]})
        side = lambda g: f'<a class="btn" href="/cleanup/compare?g={g["photos"][0]["id"]}{"" if show == "all" else f"&show={show}"}">Side by side</a>'
        rows = "".join(f'<section class="clset near"{group_ids(r["id"] for r in g["photos"])}>{when(g)}<div class="clr">{"".join(cell(d, r, j, names, vs) for r in g["photos"])}</div>{decide(j, side(g))}</section>' for g, j in zip(some, told))
        return page("Similar photos", head + rows + S.pager(pg, total, per, "/cleanup/similar" + ("" if show == "all" else f"?show={show}")) + "<script>clCount()</script>", "cleansimilar")

    @app.route("/cleanup")
    def cleanup():
        d = db()
        seen, busy, on = looked(d), COPIES["state"] == "running", S.look_on(d)
        ready = seen and (not on or d.execute("SELECT 1 FROM meta WHERE k='moments_seen'").fetchone())
        l = overview(d)
        every = {i for _, rows in l for r in rows for i in r[4]} - may_go(d)[1]  # a photo can be in more than one of them, and counts once
        find = lambda text, cls="": f'<button class="{cls}" onclick="clFind(this)">{ic("copy", 16)}<span>{text}</span></button>'
        first = next((r[2] for _, rows in l for r in rows if r[3]), None)
        if every:
            big = (f'<div class="clbig">{size(space(d, every))}</div><p><b>{len(every):,}</b> {"photos" if len(every) != 1 else "photo"} you may not need</p>'
                   '<p class="muted">What could be freed if the best of each, your favourites and your albums stay. Each photo counts once. Space is only free after you delete them from Trash.</p>')
        elif ready:
            big = '<p class="muted">Nothing to clean up. 🎉</p>'
        else:
            big = '<p class="muted">The same file in two folders, a smaller copy from a chat, or several shots of one moment. Whoto compares your photos once: this can take some minutes.</p>'
        if busy:
            big += f'<p class="muted">You can keep using Whoto.</p>{job_box()}'
        bar = (f'<a class="btn pri" href="{first}">Start reviewing</a>' if first else "")
        if not busy:
            bar += find("Look again") if ready and seen != now(d) else "" if ready else find("Look for copies and similar photos", "" if first else "pri")
        bar = f'<div class="bar">{bar}</div>' if bar else ""
        err = f'<p class="lookerr">{escape(COPIES["text"])}</p>' if COPIES["state"] == "error" else ""
        off = "" if on else ('<p class="muted">Without searching by what’s in a photo, only identical files are found. <a href="/search">Turn it on to find smaller copies and similar photos too</a></p>')

        def line(icon, name, url, n, ids):
            inside = f'{ic(icon, 18)}<span class="cln">{name}</span><b>{n:,}</b><span class="clmb notr">{size(space(d, ids)) if n and ids else ""}</span>'
            return f'<a class="clrow" href="{url}">{inside}</a>' if n else f'<div class="clrow">{inside}</div>'
        left = d.execute(f"SELECT COUNT(*) FROM ({BLUR_TODO})").fetchone()[0] if ready and not busy else 0
        first_time = left and not d.execute("SELECT 1 FROM photo_blur LIMIT 1").fetchone()
        blur = (f'<p class="muted clblurq"><button onclick="clFind(this,true)">{f"Look for blurry photos" if first_time else f"Check {left:,} more {"photos" if left != 1 else "photo"}"}</button> '
                '<span>Whoto opens every photo once to see how sharp it is. This can take a while, and you can stop and go on later.</span></p>') if left else ""
        secs = "".join(f'<h2 class="clsec">{title}</h2><div class="cllist">{"".join(line(*r) for r in rows)}</div>{blur if title == "Blurry photos" else ""}'
                       for title, rows in l if rows and (ready or any(r[3] for r in rows)))
        waiting = S.in_trash(d)
        note = f'<p class="muted"><a href="/trash">{len(waiting):,} {"photos" if len(waiting) != 1 else "photo"} in Trash</a> <span class="notr">· {size(sum(r["size"] or 0 for r in waiting))}</span></p>' if waiting else ""
        return page("Clean up", '<h1>Clean up</h1><p class="muted">Photos you may not need. You decide, and everything goes to Trash first. <a class="lnk" href="/trash">Open Trash</a></p>'
                    f'<section class="clcard cltop">{big}{bar}{err}{off}{note}</section>{secs}'
                    '<p class="muted">Documents, cards and IDs are never suggested here, except when the same file is there twice.</p><script>clPoll()</script>', "cleanup")

    @app.route("/cleanup/copies")
    def cleanup_copies():
        d = db()
        how = request.args.get("show") if request.args.get("show") in TABS else "all"
        l = of_kind(d, how)
        total, pg = len(l), max(1, request.args.get("page", 1, type=int))
        pg = min(pg, max(1, -(-total // PER)))
        n = {t: sum(len(e) for _, e in of_kind(d, t)) for t in TABS}
        tabs = '<div class="tabs">' + "".join(f'<a href="/cleanup/copies{"" if t == "all" else f"?show={t}"}" class="{"on" if t == how else ""}">{name} <span class="muted">{n[t]:,}</span></a>'
                                              for t, name in TABS.items() if n[t] or t in ("all", how)) + "</div>"

        go = may_go(d)[0]
        same = set(go["same"])
        some = l[(pg - 1) * PER:pg * PER]
        vs = versions(d, {i for k, e in some for i in (k["id"], *(r["id"] for r, _ in e))})
        whole = {k["id"]: [k["id"], *(r["id"] for r, _ in e)] for k, e in sets(d)}  # also what this tab doesn't show

        def cell(r, tag, best=False):
            """Only an identical file is marked for Trash on its own; the others when you say so."""
            keep = r["id"] not in same
            p = shown_path(r["path"])
            cut = max(p.rfind("/"), p.rfind(chr(92)))
            dims = f'{r["width"]:,} × {r["height"]:,}' if r["width"] and r["height"] else ""
            return (f'<div class="clc {"keep" if keep else "out"}" data-id="{r["id"]}" data-size="{r["size"] or 0}"{tags(vs, r["id"])}{"" if keep else ' data-auto="out"'}{' data-pick="1"' if best or r["id"] in S.protected(d) else ""}><a href="/photo/{r["id"]}" data-view="{r["id"]}"><img loading="lazy" src="/thumb/{r["id"]}.jpg" alt=""></a>'
                    f'<button type="button" class="clt" onclick="clTog(this)" aria-pressed="{"false" if keep else "true"}"><span class="k">{ic("shield", 14)}Keep</span><span class="o">{ic("trash", 14)}Trash</span></button>'
                    f'<div class="clw"><b>{tag}</b> <span class="notr">{dims} · {(r["size"] or 0) / 1e6:.1f} MB</span></div>'
                    f'{why_stays(d, r["id"])}<div class="path notr" title="{escape(p)}"><bdi>{escape(p[:cut])}</bdi></div></div>')
        rows = ""
        for k, e in some:
            best = "Suggested keeper" + "".join(f": {w}" for w in why_kept(k, [r for r, _ in e]))
            rows += (f'<section class="clset"{group_ids(whole[k["id"]])}><div class="clr">{cell(k, best, True)}{"".join(cell(r, HOW[h]) for r, h in e)}</div>'
                     f'<div class="cla"><button class="clgo danger" onclick="clGo([this.closest(\'.clset\')])"></button>'
                     + ('<button onclick="clPick(this)" title="Marks the others for Trash. Nothing is moved yet">Mark all but the recommended one</button>' if any(h != "same" for _, h in e) else "") +
                     '<button onclick="clApart(this)" title="Whoto won’t ask about them again">Not the same photo</button></div></section>')
        base = "/cleanup/copies" + ("" if how == "all" else f"?show={how}")
        say = {"all": "", "same": "Exactly the same file, in two places.", "small": "The same picture with fewer pixels: often from a chat or an export.",
               "again": "The same picture and size, but not the same file. One may have been edited or saved by another program."}[how]
        head = (f'<h1>The same photo twice</h1>{tabs}<p class="muted"><span>Whoto keeps the best one of each. Click Keep or Trash to change that.</span> <span>{say}</span></p>')
        if not l:
            return page("The same photo twice", head + '<p class="muted">No copies found. 🎉</p>', "cleancopies")
        head += save_line(d, [i for t in ("same", "small", "again") if how in ("all", t) for i in go[t]])
        bar = (f'<div class="bar sticky clbar"><button class="danger" id="clpage" onclick="clGo([...document.querySelectorAll(\'.clset\')])"></button>'
               + (f'<button class="danger" onclick="clAll({len(same)})">{ic("trash", 16)}<span>{f"Move all {len(same):,} identical files" if len(same) > 1 else "Move 1 identical file"} to Trash…</span></button>'
                  if same and how in ("all", "same") else "") + "</div>")
        return page("The same photo twice", head + bar + rows + S.pager(pg, total, PER, base) + "<script>clCount()</script>", "cleancopies")
