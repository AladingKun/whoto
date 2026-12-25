"""One library: the search, the list, the calendar, the map and a person's page all show the same photos for the same question."""
import json
import re
from urllib.parse import parse_qsl, urlsplit

import pytest

import whoto
from conftest import client_for, get
from whoto.search import parse


@pytest.fixture
def lib(family_library):
    path, ids = family_library
    db = whoto.open_db(path)
    phs = [r[0] for r in db.execute("SELECT id FROM photos ORDER BY id")]
    for i, (la, lo, place) in enumerate(((48.8, 2.3, "Paris, Ile-de-France, France"), (45.7, 4.8, "Near Lyon, France"), (1.3, 179.9, "Singapore"), (1.3, -179.9, "Singapore"))):
        db.execute("INSERT INTO photo_gps(photo_id, lat, lon, place) VALUES(?,?,?,?)", (phs[i], la, lo, place))
    db.execute("UPDATE photos SET taken=NULL WHERE id=?", (phs[-1],))
    db.commit()
    db.close()
    return path, ids, phs, client_for(path)


def main(c, u):
    return get(c, u).get_data(as_text=True).split("<main>")[1].split("</main>")[0]


def shown(c, u):
    return {int(x) for x in re.findall(r'<a href="/photo/\d+" data-view="(\d+)"', main(c, u))}


def count(c, u):
    return int(re.search(r'class="pcount"><b>([\d,]+)', main(c, u))[1].replace(",", ""))


def goes(c, u):
    """Where an address leads: [(name, value)]."""
    r = get(c, u)
    assert r.status_code == 302 and urlsplit(r.location).path == "/photos", u
    return parse_qsl(urlsplit(r.location).query)


def test_a_sentence_becomes_a_filter(lib):
    path, ids, phs, c = lib
    a, b = str(ids["A"]), str(ids["B"])
    for q, want in (("Person A", [("who", a)]), ("Person A and Person B in 2010", [("who", a), ("who", b), ("when", "2010")]), ("Person A in Paris at sunset", [("who", a), ("at", "Paris"), ("show", "sunset")]),
                    ("only Person A 2010-2012", [("who", a), ("alone", "1"), ("when", "2010..2012")]), ("summer 2011", [("when", "summer-2011")]), ("in July", [("when", "m7")]), ("every summer", [("when", "summer")]),
                    ("since 2011", [("when", "2011..")]), ("before 2011", [("when", "..2010")]), ("4 July 2010", [("when", "2010-07-04")]), ("<b>x", [("show", "<b>x")])):
        assert goes(c, "/search?" + __import__("urllib.parse").parse.urlencode({"q": q})) == want, q
    assert "sform" in main(c, "/search") and "sform" in main(c, "/search?q=+")
    q = parse("2010-2012 every summer", [], {})
    assert q.months and q.start == "2010" and goes(c, "/search?q=2010-2012+every+summer") == [("when", "summer,2010..2012")]
    assert "Summer, any year" in re.sub(r"<[^>]+>", "", main(c, "/photos?when=summer,2010..2012"))


def test_the_same_photos_everywhere(lib):
    path, ids, phs, c = lib
    db = whoto.open_db(path)
    dated = {r[0] for r in db.execute("SELECT id FROM photos WHERE taken IS NOT NULL")}
    db.close()
    a, b = ids["A"], ids["B"]
    for q in ("", f"who={a}", f"who={a}&who={b}", f"who={a}&alone=1", "at=France", "at=Paris&at=France", "place=no", "faces=named", "when=1999..", "caption=no", "box=1,179,2,181", "box=40,0,50,10"):
        want = shown(c, "/photos?" + q)
        assert count(c, "/photos?" + q) == len(want), q
        # the calendar
        html = main(c, "/photos?as=calendar&" + q)
        assert count(c, "/photos?as=calendar&" + q) == len(want)
        years = re.findall(r'class="cyc" href="([^"]+)"', html)
        got = set()
        for u in years:
            for day in re.findall(r'<a class="cd l\d[^"]*" href="([^"]+)"', main(c, u.replace("&amp;", "&"))):
                assert "as=" not in day
                got |= shown(c, day.replace("&amp;", "&"))
        assert got == want & dated, q
        # the map: what's outside the area is on it too, for moving the map
        j = json.loads(re.search(r'id="mapd">(.*?)</script>', main(c, "/photos?as=map&" + q))[1])
        assert {p[0] for p in j["pts"]} == (shown(c, "/photos?" + "&".join(x for x in q.split("&") if "box" not in x)) & set(phs[:4])), q
    assert shown(c, "/photos?box=1,179,2,181") == set(phs[2:4]) and shown(c, "/photos?box=40,0,50,10") == set(phs[:2])
    for bad in ("box=1,2,3", "box=a,b,c,d", "box=9,9,1,1", "box=nan,1,2,3", "as=what", "when=summer,x", "when=,", "who=1e9"):
        assert shown(c, "/photos?" + bad) == set(phs), bad
    # a person's page
    assert shown(c, f"/p/{a}") == shown(c, f"/photos?who={a}") and shown(c, f"/p/{a}?who={b}") == shown(c, f"/photos?who={a}&who={b}")
    assert shown(c, f"/p/{a}?alone=1") == shown(c, f"/photos?who={a}&alone=1")
    j, k = get(c, f"/api/photos/facets?of={a}").get_json(), get(c, f"/api/photos/facets?who={a}").get_json()
    assert j["total"] == k["total"] and j["years"] == k["years"] and a not in [w[0] for w in j["who"]] and j["picked"] == [] and k["picked"] == [a]
    for i, _, _, n in j["who"]:
        assert n == len(shown(c, f"/p/{a}?who={i}"))


def test_old_addresses_still_work(lib):
    _, ids, phs, c = lib
    a, b = str(ids["A"]), str(ids["B"])
    for u, want in ((f"/together?ids={a},{b}&only=1&sort=old", [("who", a), ("who", b), ("alone", "1"), ("sort", "old")]), ("/together", []), ("/nopeople", [("faces", "none")]), ("/calendar", [("as", "calendar")]),
                    ("/calendar?y=2012", [("when", "2012"), ("as", "calendar")]), (f"/calendar?m=2012-06&person={a}", [("who", a), ("when", "2012-06"), ("as", "calendar")]),
                    ("/calendar?d=2012-06-01&show=people", [("faces", "any"), ("when", "2012-06-01")]), ("/calendar?y=1801&best=1", [("as", "calendar")]),
                    (f"/places?person={a},{b}", [("who", a), ("who", b), ("as", "map")]), ("/places?photo=3", [("photo", "3"), ("as", "map")]), ("/places?box=1,2,3,4", [("box", "1,2,3,4"), ("as", "map")])):
        assert goes(c, u) == want, u


def test_filters_stay_when_the_view_changes(lib):
    _, ids, phs, c = lib
    a = ids["A"]
    for v in ("", "&as=calendar", "&as=map"):
        html = main(c, f"/photos?who={a}&when=2010{v}").replace("&amp;", "&")
        links = re.findall(r'href="([^"]+)"', html.split('pviews">')[1].split("</div>")[0])
        assert links == [f"/photos?who={a}&when=2010", f"/photos?who={a}&when=2010&as=calendar", f"/photos?who={a}&when=2010&as=map"]
        assert f'title="Clear" href="/photos?when=2010{v}"' in html
    page = main(c, f"/p/{a}?when=2010")
    assert f'title="Clear" href="/p/{a}"' in page and "pviews" not in page


def test_when_nothing_fits_it_says_what_would(lib):
    _, ids, phs, c = lib
    a = ids["A"]
    html = main(c, f"/photos?who={a}&when=1801")
    tries = re.findall(r'<a class="btn" href="([^"]+)"><span>Without</span> <b>(.*?)</b> <span class="muted">(\d+) photo', html)
    assert [(t[0], int(t[2])) for t in tries] == [(f"/photos?who={a}", len(shown(c, f"/photos?who={a}")))]  # without the name there's nothing either
    assert "tryit" not in main(c, "/photos?when=1801") and "No photos fit" in main(c, "/photos?when=1801")


def test_several_people_and_one_day(lib):
    path, ids, phs, c = lib
    a, b = ids["A"], ids["B"]
    html = main(c, f"/photos?who={a}&who={b}")
    assert "Just them" in html and f"/photos?who={a}&amp;who={b}&amp;alone=1" in html and "Just them" not in main(c, f"/photos?who={a}") and "Just them" in main(c, f"/p/{a}?who={b}")
    db = whoto.open_db(path)
    days = sorted({r[0][:10] for r in db.execute("SELECT taken FROM photos WHERE taken IS NOT NULL")})
    db.close()
    html = main(c, f"/photos?when={days[1]}")
    assert f'href="/photos?when={days[0]}"' in html and f'href="/photos?when={days[2]}"' in html and "calKeys" in html
    assert "calKeys" not in main(c, f"/photos?when={days[1][:7]}")


def test_the_search_box_opens_photos(lib):
    _, ids, phs, c = lib
    j = get(c, "/api/search?q=lyon").get_json()
    assert [(x["label"], x["n"]) for x in j] == [("Lyon, France", 1)] and shown(c, j[0]["url"]) == {phs[1]}
    for q in ("2010", "2010-06"):
        for x in get(c, "/api/search?q=" + q).get_json():
            assert len(shown(c, x["url"])) == x["n"], x
    assert "<script>x" not in main(c, "/photos?show=<script>x")
