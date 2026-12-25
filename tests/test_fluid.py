"""Updating pages in place, the button that shows what runs, chosen photos copied to a folder, and searches where nothing fits."""
import re
from pathlib import Path

import whoto
from conftest import client_for, get, post
from whoto.web import shared

STATIC = Path(shared.__file__).parent / "static"


def test_every_part_of_the_script_is_used():
    files = {p.stem for p in (STATIC / "js").glob("*.js")}
    assert files == set(shared.JS_PARTS)


def test_functions_the_pages_call_exist(family_library):
    """onclick="name(…)" on the pages: a renamed function would only show when someone clicks."""
    db_path, ids = family_library
    c = client_for(db_path)
    have = set(re.findall(r"\b(?:function|const|let)\s+([A-Za-z_]\w*)", shared.JS))
    for u in ("/", "/folders", "/settings", "/todo", "/suggest", "/suggest?view=pairs", "/unsorted", "/strangers", "/photo/1", "/calendar?y=2012&best=1",
              f"/p/{ids['A']}", f"/p/{ids['A']}?tab=faces", f"/p/{ids['A']}?tab=family"):
        html = get(c, u).get_data(as_text=True)
        used = {m for a in re.findall(r'on(?:click|change)="([^"]*)"', html) for m in re.findall(r"(?<![.\w])([a-zA-Z_]\w*)\(", a)}
        missing = used - have - {"if", "confirm", "getElementById", "closest", "remove", "event"}
        assert not missing, (u, missing)


def test_jobs_say_what_runs_and_how_it_ended(library):
    app = whoto.create_app(str(library[0]))
    c, job = app.test_client(), app.whoto.JOB
    j = get(c, "/api/jobs").get_json()
    assert j["jobs"] == []
    job.update(state="running", text="Scanning photos: 5 of 10 · 7 faces", done=5, total=10)
    r = get(c, "/api/jobs").get_json()["jobs"]
    assert r == [{"k": "scan", "text": "Scanning photos: 5 of 10 · 7 faces", "done": 5, "total": 10, "href": "/folders"}]
    job.update(state="done", text="Done: 10 photos.")
    j = get(c, "/api/jobs").get_json()
    assert j["jobs"] == [] and j["ended"]["scan"]["text"] == "Done: 10 photos."


def copy_photos(c, app, ids, path, mode="copy"):
    r = post(c, "/api/export", {"photos": ids, "path": str(path), "mode": mode}).get_json()
    if r.get("error"):
        return r["error"]
    for _ in range(200):
        s = get(c, "/api/export/status").get_json()
        if s["state"] != "running":
            return s["text"]
        __import__("time").sleep(0.02)


def test_copy_chosen_photos(library, tmp_path, tmp_path_factory):
    db_path, _ = library
    con = whoto.open_db(db_path)
    rows = con.execute("SELECT id, path FROM photos ORDER BY id LIMIT 4").fetchall()
    # another folder with a photo of the same name, and a photo that's gone
    other = tmp_path / "other" / Path(rows[0]["path"]).name
    other.parent.mkdir()
    other.write_bytes(Path(rows[0]["path"]).read_bytes() + b"different")
    con.execute("UPDATE photos SET path=? WHERE id=?", (str(other), rows[1]["id"]))
    Path(rows[3]["path"]).unlink()
    con.commit()
    con.close()
    app = whoto.create_app(str(db_path))
    c, out, ids = app.test_client(), tmp_path_factory.mktemp("out") / "best", [r["id"] for r in rows]
    assert copy_photos(c, app, ids, out) == "Done: 3 photos copied, 1 not found on disk."
    names = {p.name for p in out.iterdir()}
    assert len(names) == 4 and other.stem + f" ({ids[1]}).jpg" in names  # nothing overwritten; and the mark that keeps scans out
    assert copy_photos(c, app, ids, out) == "Done: 0 photos copied, 3 were already there, 1 not found on disk."
    assert "inside" in copy_photos(c, app, ids, Path(rows[0]["path"]).parent)  # not into a folder Whoto scans
    # a folder with someone's own photos in it can still be scanned later
    mine = out.parent / "mine"
    mine.mkdir()
    (mine / "mine.jpg").write_bytes(b"x")
    copy_photos(c, app, ids[:1], mine)
    assert not list(mine.glob(".whoto*")) and (mine / "mine.jpg").read_bytes() == b"x"


def test_a_search_where_nothing_fits_says_what_would(family_library):
    db_path, ids = family_library
    c = client_for(db_path)
    page = lambda u: get(c, u).get_data(as_text=True).split("<main>")[1].split("</main>")[0]
    html = page("/search?q=Person+A+in+1999")
    links = re.findall(r'<a class="btn" href="([^"]+)"><span>Without</span> <b><span(?: class="(\w*)")?>([^<]+)</span></b> <span class="muted">([^<]+)</span>', html)
    assert [(x[2], x[3]) for x in links] == [("1999", "4 photos")]  # without the name there's nothing either: not offered
    html = page(links[0][0].replace("&amp;", "&"))
    assert "1999" not in re.sub(r"<[^>]+>", "", html) and html.count("data-view") == 4
    assert "tryit" not in page("/search?q=1999")  # only one part: nothing to leave out
    # × on a part of a search that found something
    html = page("/search?q=Person+A+in+2010")
    assert html.count('title="Search without this"') == 2 and html.count("data-view") == 1
    assert page("/search?q=Person+A+in+2010&drop=0,7,zz")  # numbers that aren't there don't matter
