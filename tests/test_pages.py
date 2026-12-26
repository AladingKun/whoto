"""Every page loads, in every language, and the JavaScript in it is valid (checked with Node.js when it's
installed: a syntax error there breaks every button on the page)."""
import re
import shutil
import sqlite3
import subprocess

import pytest

from conftest import client_for, get
from whoto.web.langs import LANGS, ORDER

PAGES = ["/", "/?sort=az", "/photos", "/photos?favorite=1", "/albums", "/photos?as=calendar", "/photos?as=calendar&when=2012", "/photos?as=calendar&when=2012-06", "/photos?as=map", "/photos?when=2012-06-01", "/calendar?y=2012&best=1", "/peoplemap",
         "/peoplemap?view=family", "/peoplemap?view=problems", "/todo", "/settings", "/folders", "/suggest",
         "/suggest?view=pairs", "/unsorted", "/edits", "/edits?tab=written", "/strangers", "/strangers?tab=name", "/strangers?tab=all&pmin=2&pmax=9&dmin=1&sort=new",
         "/edits", "/edits?tab=written", "/about", "/unreadable", "/trash", "/cleanup", "/cleanup/copies", "/cleanup/similar", "/cleanup/compare", "/photos?blur=1", "/api/trash/status", "/api/photos/facets", "/api/running", "/check", "/missing", "/search", "/photos?show=beach&when=2011"]


def first_ids(db_path):
    con = sqlite3.connect(str(db_path))
    try:
        return (con.execute("SELECT MIN(person_id) FROM faces").fetchone()[0],
                con.execute("SELECT MIN(id) FROM photos").fetchone()[0],
                con.execute("SELECT MIN(id) FROM faces").fetchone()[0])
    finally:
        con.close()


@pytest.fixture
def pages(library):
    pid, ph, fid = first_ids(library[0])
    return PAGES + [f"/p/{pid}", f"/p/{pid}?tab=family", f"/p/{pid}?tab=life", f"/p/{pid}?tab=faces", f"/p/{pid}?tab=maybe",
                    f"/photo/{ph}", f"/thumb/{ph}.jpg", f"/img/{ph}.jpg", f"/face/{fid}.jpg",
                    "/api/people", "/api/todo/counts", "/api/folders/status", "/api/search?q=20"]


@pytest.mark.parametrize("lang", ORDER)
def test_every_page_loads(library, pages, lang):
    c = client_for(library[0])
    c.set_cookie("lang", lang, domain="127.0.0.1")
    bad = {u: r.status_code for u in pages if (r := get(c, u)).status_code != 200}
    assert not bad, bad


def test_empty_library_shows_the_welcome(tmp_path):
    c = client_for(tmp_path / "library.db")
    html = get(c, "/").get_data(as_text=True)
    assert "Welcome to Whoto" in html and "addFolder()" in html


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js isn't installed")
def test_page_scripts_are_valid_javascript(library, tmp_path):
    c = client_for(library[0])
    seen = set()
    for u in PAGES:
        for i, js in enumerate(re.findall(r"<script>(.*?)</script>", get(c, u).get_data(as_text=True), re.S)):
            if js in seen:
                continue
            seen.add(js)
            f = tmp_path / f"page{len(seen)}.js"
            f.write_text(js, encoding="utf-8")
            r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
            assert r.returncode == 0, f"{u} script {i}: {r.stderr[:600]}"
    assert len(seen) >= 3


@pytest.mark.parametrize("lang", [c for c in ORDER if c != "en"])
def test_translations_load(library, lang):
    c = client_for(library[0])
    c.set_cookie("lang", lang, domain="127.0.0.1")
    assert f'/i18n/{lang}.js?v=' in get(c, "/").get_data(as_text=True)
    r = get(c, f"/i18n/{lang}.js")
    assert r.status_code == 200 and "Welcome to Whoto" in r.get_data(as_text=True)
    assert get(c, "/i18n/xx.js").status_code == 404


@pytest.mark.parametrize("lang", [c for c in ORDER if c not in ("en", "zh")])
def test_every_language_has_every_text(lang):
    """Each language translates the same English texts as Chinese, keeping their numbers, names, months and
    weekdays ({n} {x} {m} {w}; or {1}, {2} … for all of them, in another order)."""
    L, want = LANGS[lang], LANGS["zh"]["text"]
    assert set(L["text"]) == set(want)
    assert len(L["months"]) == len(L["months_short"]) == 12 and len(L["weekdays"]) == 7 and len(L["wrap"]) == 3
    for k, v in L["text"].items():
        slots = re.findall(r"\{([nxmw])\}", k)
        pos = re.findall(r"\{(\d)\}", v)
        if pos:
            assert sorted(set(pos)) == [str(i) for i in range(1, len(slots) + 1)], (k, v)
            assert not re.search(r"\{[nxmw]\}", v), (k, v)
        else:
            assert sorted(re.findall(r"\{([nxmw])\}", v)) == sorted(slots), (k, v)
