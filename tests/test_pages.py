"""Every page loads, in English and Chinese, and the JavaScript in it is valid (checked with Node.js when it's
installed: a syntax error there breaks every button on the page)."""
import re
import shutil
import sqlite3
import subprocess

import pytest

from conftest import client_for, get

PAGES = ["/", "/?hidden=1", "/?sort=az", "/photos", "/together", "/calendar", "/places", "/peoplemap",
         "/peoplemap?view=family", "/peoplemap?view=problems", "/todo", "/settings", "/folders", "/suggest",
         "/suggest?view=pairs", "/unsorted", "/strangers", "/strangers?max=0&sort=most", "/strangers?max=0&days=1",
         "/copies", "/nopeople", "/check"]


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
    return PAGES + [f"/p/{pid}", f"/p/{pid}?tab=family", f"/p/{pid}?tab=faces", f"/p/{pid}?tab=maybe",
                    f"/photo/{ph}", f"/thumb/{ph}.jpg", f"/img/{ph}.jpg", f"/face/{fid}.jpg",
                    "/api/people", "/api/todo/counts", "/api/folders/status", "/api/search?q=20"]


@pytest.mark.parametrize("lang", ["en", "zh"])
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


def test_chinese_translations_load(library):
    c = client_for(library[0])
    r = get(c, "/i18n/zh.js")
    assert r.status_code == 200 and "Welcome to Whoto" in r.get_data(as_text=True)
