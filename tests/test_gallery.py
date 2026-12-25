"""How the photos are shown (squares, whole, masonry, by day, contact sheet, one at a time), and filters added to a search by hand."""
import re
from datetime import date

import cv2
import numpy as np
import pytest

import whoto

from conftest import client_for, get
from whoto.search import parse
from whoto.web import gallery


def main(c, u):
    r = get(c, u)
    assert r.status_code == 200, u
    return r.get_data(as_text=True).split("<main>")[1].split("</main>")[0]


@pytest.mark.parametrize("view", gallery.VIEWS)
def test_every_view_shows_every_photo(family_library, view):
    db_path, ids = family_library
    c = client_for(db_path)
    usual = re.findall(r'data-view="(\d+)"', main(c, "/photos"))
    c.set_cookie("gv", view, domain="127.0.0.1")
    html = main(c, "/photos")
    assert re.findall(r'data-view="(\d+)"', html) == usual and f"v-{view}" in html
    assert ("--r:" in html) == (view not in ("squares", "contact"))
    assert ('class="day"' in html) == (view == "timeline") and ('class="cap"' in html) == (view == "focus")
    assert ("/img/" in html) == (view == "focus")
    assert ('type="range"' in html) == (view != "focus")
    assert f'data-per="{gallery.VIEWS[view][5] or 200}"' in html if 'class="pager"' in html else True
    for u in (f"/p/{ids['A']}", "/nopeople", f"/together?ids={ids['A']},{ids['B']}", "/search?q=Person+A"):
        main(c, u)


def test_the_size_chosen_is_kept_and_stays_in_its_limits(library):
    c = client_for(library[0])
    c.set_cookie("gv", "contact", domain="127.0.0.1")
    for said, got in (("40", "--gs:40px"), ("4000", "--gs:110px"), ("1", "--gs:28px")):
        c.set_cookie("gs_contact", said, domain="127.0.0.1")
        assert got in main(c, "/photos")
    c.set_cookie("gs_contact", "a;b", domain="127.0.0.1")
    c.set_cookie("dpr", "nan", domain="127.0.0.1")
    assert "--gs" not in main(c, "/photos")
    c.set_cookie("gv", "nonsense", domain="127.0.0.1")
    assert "v-squares" in main(c, "/photos")


def test_pictures_in_three_sizes(library):
    c = client_for(library[0])
    side = lambda u: max(cv2.imdecode(np.frombuffer(get(c, u).data, np.uint8), 1).shape[:2])
    small, usual, large = (side(f"/thumb/1.jpg{q}") for q in ("?s=s", "", "?s=l"))
    assert small <= gallery.SMALL and small <= usual <= gallery.USUAL and usual <= large <= gallery.LARGE


def test_seasons():
    P = [(1, "Anna")]
    ask = lambda t, P=P, **k: parse(t, P, {"paris": "Paris"}, today=date(2026, 12, 25), **k)
    for t in ("Anna in Paris during summer 2022", "Anna, Paris, Sommer 2022", "2022年夏天 Anna Paris"):
        q = ask(t)
        assert (q.start, q.end, q.people, q.places, q.text) == ("2022-06", "2022-08", [1], ["Paris"], "")
    assert ask("winter 2021").end == "2022-02" and ask("summer 2022", south=True).start == "2022-12"
    assert ask("Anna every summer").months == {6, 7, 8} and ask("last winter").start == "2025-12"
    for t in ("summer dress", "fall leaves", "spring flowers"):  # something to see
        assert ask(t).text == t and not ask(t).months
    q = ask("Summer in winter", [(2, "Summer")])
    assert q.people == [2] and q.months == {12, 1, 2}  # a name comes first


def test_filters_added_by_hand(family_library):
    db_path, ids = family_library
    c = client_for(db_path)
    n = lambda u: main(c, u).count("data-view=")
    chips = lambda u: re.findall(r'data-kind="(\w+)" data-v="([^"]*)"', main(c, u))
    a, b = ids["A"], ids["B"]
    assert n(f"/search?q=&who={a}") == n("/search?q=Person+A") > 0
    assert n(f"/search?q=Person+A&who={b}") == n("/search?q=Person+A+and+Person+B") and n(f"/search?q=Person+A&who={a}") == n("/search?q=Person+A")
    assert chips(f"/search?q=Person+A+in+1999&when=2010") == [("person", str(a)), ("date", "2010")]  # takes the place of the one in the sentence
    assert n(f"/search?q=Person+A+in+1999&when=2010") == n("/search?q=Person+A+in+2010") == 1
    assert n("/search?q=&when=2009..2011") >= n("/search?q=&when=2010") and n("/search?q=&when=..2010") and n("/search?q=&when=2010..")
    for w, shown in (("summer", "Summer, any year"), ("winter-2010", "2010/11"), ("m7", "July, any year"), ("2010-07-04", "4 July 2010"), ("2010-07", "July 2010")):
        assert shown in re.sub(r"<[^>]+>", "", main(c, "/search?q=&when=" + w)), w
    # what makes no sense is left out
    assert "class=\"chip" not in main(c, "/search?q=&when=2010-13&who=99999&who=x&at=Nowhere&alone=1&show=+")
    # without one part again: also the sentence's own date doesn't come back
    html = main(c, f"/search?q=Person+A+in+1999&when=2010")
    minus = [x.replace("&amp;", "&") for x in re.findall(r'data-kind="date"[^>]*data-minus="([^"]+)"', html)]
    assert chips(minus[0]) == [("person", str(a))]
    html = main(c, f"/search?q=Person+A&alone=1")
    minus = re.findall(r'data-kind="alone"[^>]*data-minus="([^"]+)"', html)[0].replace("&amp;", "&")
    assert chips(minus) == [("person", str(a))]
    # an odd text stays text
    assert "<script>x" not in main(c, "/search?q=&show=<script>x")
    assert get(c, "/api/search/places").get_json() == []


def test_the_line_at_the_side(library, monkeypatch):
    """Its months and days are those of the list, in the same order, so that each one's first photo is where it says."""
    import json
    db = whoto.open_db(library[0])
    db.execute("DELETE FROM faces")
    db.execute("DELETE FROM photos")
    for i in range(70):
        db.execute("INSERT INTO photos(path, mtime, size, width, height, taken, nfaces) VALUES(?,1,1,4,3,?,0)",
                   (f"/x/{i}.jpg", None if i % 10 == 9 else f"{2000 + i // 12}-{i % 12 + 1:02d}-{i % 3 + 1:02d} 10:00:00"))
    db.commit()
    db.close()
    c = client_for(library[0])
    for u in ("/photos", "/photos?sort=old", "/nopeople"):
        html = main(c, u)
        ids = [int(x) for x in re.findall(r'data-view="(\d+)"', html)]
        d = json.loads(re.search(r'id="raild">(.*?)</script>', html)[1])
        days = get(c, u + ("&" if "?" in u else "?") + "rail=1").get_json()
        assert sum(n for _, n in d["months"]) == sum(x[1] for x in days) == len(ids) == 70
        at = 0
        for k, n, some in days:
            assert some[0] == ids[at] and set(some) <= set(ids[at:at + n]) and len(some) == min(n, 4)
            at += n
        months = {}
        for k, n, _ in days:
            months[k[:7]] = months.get(k[:7], 0) + n
        assert list(months.items()) == [tuple(x) for x in d["months"]] and days[-1][0] == ""  # without a date: last
        assert 'class="jump"' not in html
