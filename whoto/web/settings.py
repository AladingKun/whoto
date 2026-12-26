"""Settings, Folders and scanning, Backups and Export."""

import json
import os
import sqlite3
from contextlib import closing

from .. import device, nvidia
from ..backups import (
    backup_conf, BACKUP_EVERY, BACKUP_KEEPS, BACKUP_WHY, list_backups, make_backup, pending_restore_file,
)
from ..db import bump_faces_version, connect_db, open_db
from ..export import export_people, export_photos, export_rows, inside_roots
from ..grouping import recluster
from ..models import FINDERS, get_finder, pick_providers
from ..look import forget_looks
from ..paths import can_pick_folder, local_path, pick_folder, reveal_in_folder, save_roots, scan_roots, shown_path
from ..places import map_offline
from ..scan import scan_folders, scan_notes
from .icons import ic
from .langs import NAMES


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify, request
    from markupsafe import escape
    import threading
    addf_html, body, db, db_path, JOB, job_lock, lang = S.addf_html, S.body, S.db, S.db_path, S.JOB, S.job_lock, S.lang
    memo, models_dir, page, places_start, theme = S.memo, S.models_dir, S.page, S.places_start, S.theme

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
            info = {}
            found, scanned, nf, _ = scan_folders(con, roots, models_dir, progress=prog, stop=lambda: JOB["stop"], full=full, info=info)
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
                JOB.update(state="done", text=f"Full rescan done: {scanned:,} photos read again, {nf:,} new faces." + scan_notes(info))
                places_start()
                return
            if scanned:
                JOB.update(text=f"Updating groups ({nf:,} new faces) …", done=0, total=0)
                recluster(con, progress=grp)
            JOB.update(state="done", text=(f"Done: {found:,} photos, {scanned:,} new or changed, {nf:,} new faces."
                                           if scanned else f"Done: {found:,} photos, nothing new.") + scan_notes(info))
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
        ids = [r[0] for r in d.execute("SELECT id FROM photos WHERE path LIKE ? ESCAPE '\\'", (like,))]
        if ask := S.ask_first(d, ids, forever=True):
            return ask
        try:  # Undo can't bring a folder back: keep a backup from right before
            make_backup(db_path, "folder")
        except Exception as e:
            return jsonify(error=f"Couldn't save a backup first, so nothing was changed: {e}")
        bump_faces_version(d, photos=True)
        d.execute("DELETE FROM photos WHERE path LIKE ? ESCAPE '\\'", (like,))
        del roots[p]
        save_roots(d, roots)
        d.commit()
        forget_looks(db_path, ids)
        return jsonify(ok=True, label=f"Took {shown_path(p)} out of Whoto ({n:,} photos)")

    def finder_html(d):
        cur = get_finder(d)
        n = d.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
        rate = {"standard": 70, "accurate": 40}[cur]  # photos a second, measured on this computer's kind of setup
        if pick_providers("auto")[0] == device.CPU:
            rate = {"standard": 3, "accurate": 2}[cur]
        mins = max(1, round(n / rate / 60))
        return (f'<div class="fcard finder"><div class="ftitle">Full rescan</div>'
                f'<div class="bar" style="margin:10px 0 0"><button onclick="fullRescan({n},{mins},\'{FINDERS[cur][0]}\')">{ic("scan", 16)}Full rescan…</button>'
                f'<span class="muted">Reads all {n:,} photos again with the face finder <b>{FINDERS[cur][0]}</b> '
                f'(<a href="/settings">Settings</a>; about {mins} minutes). Names are kept. Asks first.</span></div></div>')

    @app.route("/folders")
    def folders():
        d = db()
        roots = scan_roots(d)
        if roots and not d.execute("SELECT 1 FROM meta WHERE k='folders'").fetchone():
            save_roots(d, roots)  # worked out from the photos once; kept from now on
            d.commit()

        def make():  # photos and faces per folder, and per folder just below it
            out, inside = {}, [(r, os.path.join(r, "")) for r in roots]
            for path, nf in d.execute("SELECT path, nfaces FROM photos WHERE missing_since IS NULL"):
                for r, start in inside:
                    if path.startswith(start):
                        rest = path[len(start):]
                        sub = rest.split(os.sep, 1)[0] if os.sep in rest else ""
                        o = out.setdefault(r, {"n": 0, "f": 0, "subs": {}})
                        o["n"] += 1
                        o["f"] += nf or 0
                        s = o["subs"].setdefault(sub, [0, 0])
                        s[0] += 1
                        s[1] += nf or 0
                        break
            return out
        everything = [r[0] for r in d.execute("SELECT path FROM photos")]  # with the missing ones: they'd leave with the folder too
        stats = memo(("folders", json.dumps(sorted(roots))), make)
        cards = []
        for r, info in sorted(roots.items()):
            st = stats.get(r, {"n": 0, "f": 0, "subs": {}})
            here = os.path.isdir(r)
            inside = os.path.join(r, "")
            in_all = sum(p.startswith(inside) for p in everything)
            subs = sorted(st["subs"].items(), key=lambda kv: (kv[0] == "", kv[0].lower()))
            sub_rows = "".join(
                f'<div class="frow"><span class="fname">{ic("folder", 16)}{escape(s) if s else "<i>Photos directly in this folder</i>"}</span>'
                f'<span class="muted">{c[0]:,} photos · {c[1]:,} faces</span></div>' for s, c in subs)
            cards.append(
                f'<div class="fcard" data-path="{escape(r)}"><div class="fhead"><div class="ficon">{ic("folder", 22)}</div>'
                f'<div class="ftext"><div class="ftitle">{escape(shown_path(r))}</div>'
                f'<div class="muted">{st["n"]:,} photos · {st["f"]:,} faces · '
                + (f'last scanned {escape(info["scanned"])}' if info.get("scanned") else "scanned before Whoto kept track")
                + ("" if here else ' · <b class="warn">can\'t be found right now (drive not connected?)</b> Its photos and names are kept.') + '</div></div>'
                f'<div class="fact"><button class="pri" onclick="scanFolders([this.closest(\'.fcard\').dataset.path])" '
                f'title="Look for new, changed and moved photos in this folder"{" disabled" if not here else ""}>{ic("refresh", 16)}Scan for new photos</button>'
                f'<details class="more"><summary class="btn">{ic("more", 16)}</summary><div class="menu" style="right:0;left:auto">'
                f'<button onclick="revealFolder(this.closest(\'.fcard\').dataset.path)"><b>Show in folder</b><span>Open it in File Explorer.</span></button>'
                f'<button onclick="moveFolder(this.closest(\'.fcard\').dataset.path)"><b>The folder moved…</b>'
                f'<span>It\'s in another place now, or its drive has another letter. Names are kept.</span></button>'
                f'<hr><button class="mdanger" onclick="removeFolder(this.closest(\'.fcard\').dataset.path,{in_all})"><b>Take out of Whoto…</b>'
                f'<span>Its photos and faces leave the library. The files on disk aren\'t touched. Asks first.</span></button>'
                f'</div></details></div></div>'
                + (f'<details class="fsubs"><summary>{len(subs):,} folder{"s" if len(subs) != 1 else ""} inside</summary>{sub_rows}</details>' if subs else "")
                + '</div>')
        body = ('<a class="crumb" href="/settings">‹ Settings</a><h1>Folders</h1><p class="muted">The folders Whoto looks in for photos. Your photos are never moved or deleted, '
                'and a file only changes when you write a date, place or caption into it.</p>'
                '<div id="scanjob" class="scanjob" style="display:none"><div class="sjtext"></div><div class="prog"><i></i></div>'
                '<button class="sjstop" onclick="stopScan()">Stop</button></div>'
                + addf_html() + S.missing_note(d) +
                f'<div class="flist">{"".join(cards) or "<p class=muted>No folders yet. Add one above.</p>"}</div>'
                + (f'<div class="bar" style="margin-top:14px"><button onclick="scanFolders(null)">{ic("refresh", 16)}Scan all folders</button>'
                   f'<span class="muted">New photos are found and grouped; names and everything you sorted are kept.</span></div>' if len(roots) > 1 else "")
                + finder_html(d)
                + backups_html() + '<script>scanPoll()</script>')
        return page("Folders", body, "folders")

    @app.post("/api/folder/reveal")
    def folder_reveal():
        p = body().get("path", "")
        if p not in scan_roots(db()):
            return jsonify(error="Unknown folder.")
        err = reveal_in_folder(p)
        return jsonify(error=err) if err else jsonify(ok=True)

    @app.route("/settings")
    def settings_page():
        every, keep = backup_conf(db_path)
        seg = lambda name, cur, opts: (f'<div class="seg" data-set="{name}">' + "".join(
            f'<button class="{"on" if k == cur else ""}{" notr" if name == "lang" else ""}" data-v="{k}">{t}</button>'
            for k, t in opts) + '</div>')
        card = lambda icon, title, text, ctl: (f'<div class="fcard"><div class="fhead"><div class="ficon">{ic(icon, 22)}</div>'
                                               f'<div class="ftext"><div class="ftitle">{title}</div><div class="muted">{text}</div></div></div>'
                                               f'<div class="setrow">{ctl}</div></div>')
        bs = list_backups(db_path)
        roots = scan_roots(db())
        nfo = len(roots)
        body = ('<div class="sets"><h1>Settings</h1>'
                + '<h2 class="fh2">General</h2>'
                + card("eye", "Appearance", "Light or dark pages. Same as system follows your computer’s setting.",
                       seg("theme", theme(), (("light", "Light"), ("dark", "Dark"), ("auto", "Same as system"))))
                + card("people", "Language", "The language of Whoto’s pages. Place names, file names and camera details stay as they are.",
                       seg("lang", lang(), NAMES.items()))
                + '<h2 class="fh2">Photos</h2>'
                + card("folder", "Photo folders", (f"Whoto looks for photos in {nfo:,} folder{'s' if nfo != 1 else ''}: "
                                                   + ", ".join(escape(shown_path(r)) for r in list(roots)[:3]) + (" …" if nfo > 3 else "") + "."
                                                   if nfo else "No folders yet."),
                       f'<a class="btn pri" href="/folders">{ic("folder", 16)}Folders and scanning</a>')
                + card("scan", "New photos", "Whoto can look in your folders for new photos by itself: a minute after it starts, "
                       "then once a day. Their faces are sorted at the next Update groups.",
                       seg("autoscan", "off" if (db().execute("SELECT v FROM meta WHERE k='autoscan'").fetchone() or [""])[0] == "off" else "on",
                           (("on", "Look every day"), ("off", "Only when I press Scan"))))
                + '<h2 class="fh2">Finding faces</h2>'
                + card("scan", "Face finder", "Finds the faces in your photos (who they are is worked out the same way with either). "
                       "New photos are scanned with it; a Full rescan on Folders reads the photos you have again.",
                       seg("finder", get_finder(db()), [(k, v[0]) for k, v in FINDERS.items()])
                       + '<div class="setopts">' + "".join(f'<div><b>{t}</b> <span class="muted">{escape(tip)}</span></div>' for t, tip in FINDERS.values())
                       + '</div>')
                + card("sliders", "Graphics card", "It finds and compares faces much faster than the processor. Automatic uses it if it works, "
                       "otherwise the processor. A change counts from the next scan.",
                       seg("device", device.check_choice(db()), (("auto", "Automatic"), ("cpu", "Processor only")))
                       + '<div id="devst" class="devst"><span class="muted">Checking your graphics card …</span></div><script>devCheck()</script>')
                + '<h2 class="fh2">Search and map</h2>'
                + card("eye", "Search by what’s in the photo", "Finds photos by what they show, like “beach at sunset”, from the search box at the top. "
                       "It all happens on this computer.", S.look_box(db()))
                + card("map", "Map", "The map on Places and on each photo’s page.",
                       seg("map", "offline" if map_offline(db()) else "online", (("online", "Online (OpenStreetMap)"), ("offline", "Offline only")))
                       + '<div class="setopts"><div><b>Online</b> <span class="muted">Detailed map pictures from OpenStreetMap over the internet. '
                         'Your photos and their locations stay on this computer, but the map server sees which part of the map you look at.</span></div>'
                         '<div><b>Offline only</b> <span class="muted">A plainer map (countries, regions, towns) drawn on this computer. '
                         'Nothing goes over the internet.</span></div></div>')
                + '<h2 class="fh2">Storage</h2>'
                + card("shield", "Backups", "A copy of the library (names, confirmations, everything you sorted; not your photos). "
                       "A backup is also saved before big steps: taking a folder out, deleting photos, deleting faces of groups, updating groups."
                       + (f' Each one is about {bs[0]["size"] / 1e9:.1f} GB.' if bs else ""),
                       '<div class="setl"><span class="tlbl">How often</span>'
                       + seg("backup_every", every, [(k, v[0]) for k, v in BACKUP_EVERY.items()]) + '</div>'
                       '<div class="setl"><span class="tlbl">Keep</span>'
                       + seg("backup_keep", str(keep), [(str(k), f"Newest {k}") for k in BACKUP_KEEPS]) + '</div>'
                       '<p class="muted setnote">Backups you make with Back up now are always kept. Keeping fewer removes '
                       'the older ones at the next backup. <a href="/folders">See the backups</a></p>')
                + '<p class="muted"><a href="/about">About Whoto</a></p></div>')
        return page("Settings", body, "settings")

    @app.post("/api/autoscan/seen")
    def autoscan_seen():
        d = db()
        d.execute("DELETE FROM meta WHERE k='autoscan_new'")
        d.commit()
        return jsonify(ok=True)

    def device_html():
        """What Whoto runs on, and if that isn't the graphics card: why, and what to do."""
        c = device.check()
        card = f' <span class="muted">·</span> <span class="notr">{escape(c["card"])}</span>' if c["card"] else ""
        if c["state"] == "works" and c["choice"] == "auto" and not c["failed"]:
            return f'<div><i class="dot on"></i><b>Using your graphics card</b>{card}</div>'
        out = f'<div><i class="dot"></i><b>Using the processor</b>{card}</div>'
        say = lambda t: f'<p class="muted">{t}</p>'
        why = lambda t: f'<p class="muted notr devwhy">{escape(t)}</p>' if t else ""
        if c["choice"] == "cpu":
            return out + (say("You chose this. Automatic would use your graphics card, which is much faster.") if c["state"] == "works" else "")
        again = f'<button onclick="devCheck(1)">{ic("refresh", 16)}Try the graphics card again</button>'
        if c["failed"]:
            return out + say("The graphics card stopped working, so the processor took over.") + why(c["failed"]) + again
        if c["state"] == "none":
            return out + say("No NVIDIA graphics card was found. Everything works, scans just take longer.")
        if c["state"] == "driver":
            return (out + say(f'The driver of your graphics card is too old: it is version {escape(c["driver"])}, and at least {c["need"]} is needed. '
                              'Update it, then restart Whoto.')
                    + '<a class="btn" href="https://www.nvidia.com/drivers" target="_blank" rel="noopener noreferrer">NVIDIA drivers</a>')
        if c["state"] == "broken" and nvidia.can_download() and not nvidia.have():
            return out + nvidia_html()
        if c["state"] == "broken" and nvidia.have():  # downloaded, but this run of Whoto can't use them (yet)
            return out + say("NVIDIA’s files are here, but your graphics card couldn’t start. Restart Whoto. If that doesn’t help, "
                             "update your graphics card’s driver.") + why(c["why"]) + again
        cmds = "".join(f'<pre class="notr devcmd">{escape(x)}</pre>' for x in device.fix_commands(c["state"]))
        if c["state"] == "package":
            return out + say("Your graphics card was found, but Whoto needs another package to use it. "
                             "Stop Whoto, run this in a terminal, and start it again.") + cmds
        return out + say("Your graphics card was found, but it couldn’t start. Usually some of NVIDIA’s files are missing. "
                         "Stop Whoto, run this in a terminal, and start it again.") + cmds + why(c["why"]) + again

    def nvidia_html():
        """The one-time download that makes an NVIDIA card work, and how far it is."""
        j, gb = nvidia.JOB, lambda n: f"{n / 1e6:,.0f} MB"
        if j["state"] == "running":
            pct = 100 * j["done"] / j["total"]
            return (f'<div data-nv="running"><p class="muted">Downloading NVIDIA’s files: {gb(j["done"])} of {gb(j["total"])}</p>'
                    f'<div class="lookbar"><i style="width:{pct:.1f}%"></i></div><button onclick="nvGo(\'stop\')">Stop</button> '
                    '<span class="muted">You can keep using Whoto.</span></div>')
        err = (f'<p class="lookerr">The download stopped:</p><p class="muted notr devwhy">{escape(j["text"])}</p>' if j["state"] == "error" else "")
        return (f'<p class="muted">Your graphics card can make scans much faster. It needs some files from NVIDIA first: a one-time download of about '
                f'{gb(j["total"])}, kept in Whoto’s own folder.</p>{err}<button class="pri" onclick="nvGo(\'start\')">{ic("export", 16)}'
                f'{"Carry on" if j["done"] or j["state"] == "error" else "Download NVIDIA’s files"}</button> '
                f'<a class="muted" href="{nvidia.LICENCE}" target="_blank" rel="noopener noreferrer">NVIDIA’s licence applies</a>')

    @app.post("/api/nvidia/<what>")
    def api_nvidia(what):
        if what == "start" and nvidia.can_download():
            nvidia.start()
        elif what == "stop":
            nvidia.JOB["stop"] = True
        return jsonify(ok=True, html=device_html())

    @app.route("/api/device")
    def api_device():
        if request.args.get("offer"):  # the Welcome page: only when a download would help
            c = device.check()
            offer = c["choice"] == "auto" and c["state"] == "broken" and nvidia.can_download() and not nvidia.have()
            return jsonify(html=nvidia_html() if offer else "")
        return jsonify(html=device_html())

    @app.post("/api/device/again")
    def api_device_again():
        device.try_again()
        return jsonify(ok=True, html=device_html())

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
        if b.get("device") in ("auto", "cpu"):
            d.execute("INSERT OR REPLACE INTO meta VALUES('device', ?)", (b["device"],))
            device.choose(b["device"])
        if b.get("map") in ("online", "offline"):
            d.execute("INSERT OR REPLACE INTO meta VALUES('map', ?)", (b["map"],))
        if b.get("backup_every") in BACKUP_EVERY:
            d.execute("INSERT OR REPLACE INTO meta VALUES('backup_every', ?)", (b["backup_every"],))
        if str(b.get("backup_keep", "")).isdigit() and int(b["backup_keep"]) in BACKUP_KEEPS:
            d.execute("INSERT OR REPLACE INTO meta VALUES('backup_keep', ?)", (str(int(b["backup_keep"])),))
        d.commit()
        return jsonify(ok=True, label="Saved")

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
                f'(taking a folder out, deleting photos, deleting faces of groups, updating groups). '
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

    # ---- Export: one folder per person (in the background)
    EXP = {"state": "idle", "text": "", "done": 0, "total": 0, "stop": False, "out": "", "first": ""}
    S.EXP = EXP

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
            EXP.update(state="running", text="Starting …", done=0, total=0, stop=False, out=out, first="")
        photos = list(dict.fromkeys(int(x) for x in b["photos"])) if b.get("photos") else None

        def run():
            con = connect_db(db_path)
            try:
                if photos:
                    wrote, there, missing, first = export_photos(
                        con, out, photos, mode, lambda t, dn, n: EXP.update(text=t, done=dn, total=n), lambda: EXP["stop"])
                    EXP.update(state="stopped" if EXP["stop"] else "done", first=str(first or ""),
                               text=("Stopped: " if EXP["stop"] else "Done: ") + f"{wrote:,} photo{'s' if wrote != 1 else ''} {'copied' if mode == 'copy' else 'linked'}"
                               + (f", {there:,} were already there" if there else "") + (f", {missing:,} not found on disk" if missing else "") + ".")
                    return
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
        return jsonify({k: v for k, v in EXP.items() if k not in ("stop", "first")} | {"shown": shown_path(EXP["out"])})

    @app.post("/api/export/stop")
    def export_stop():
        EXP["stop"] = True
        return jsonify(ok=True)

    @app.post("/api/export/reveal")
    def export_reveal():
        p = EXP["first"] or (os.path.join(EXP["out"], "people.csv") if EXP["out"] else "")
        err = reveal_in_folder(p) if p and os.path.exists(p) else "Nothing exported yet."
        return jsonify(error=err) if err else jsonify(ok=True)
