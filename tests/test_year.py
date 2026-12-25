"""Year in photos, and folding the groups on the People page."""
import re

import pytest

import whoto
from conftest import client_for, get, post


@pytest.fixture
def years(family_library):
    """6 named people, 2010 to 2013. B is away 2011-2013 but back in 2015; A and C share photos in 2012."""
    db_path, ids = family_library
    con = whoto.open_db(db_path)
    of = lambda x, y: con.execute("SELECT f.id, f.photo_id FROM faces f JOIN photos p ON p.id=f.photo_id WHERE f.person_id=? AND "
                                  "p.taken LIKE ?", (ids[x], f"{y}%")).fetchone()
    con.execute("DELETE FROM photos WHERE id IN (SELECT p.id FROM photos p JOIN faces f ON f.photo_id=p.id WHERE f.person_id=? "
                "AND substr(p.taken, 1, 4) IN ('2011', '2012'))", (ids["B"],))
    con.execute("UPDATE photos SET taken='2015-08-02 10:00:00' WHERE id=?", (of("B", 2013)[1],))
    for y, day in ((2010, 5), (2011, 6), (2013, 7)):  # D: only in 2012
        con.execute("UPDATE photos SET taken=? WHERE id=?", (f"2012-03-{day:02d} 10:00:00", of("D", y)[1]))
    for y, a, f in [(y, of("A", y)[1], of("C", y)[0]) for y in (2010, 2011, 2012, 2013)]:  # C joins A's photos, all in 2012
        con.execute("UPDATE photos SET taken=? WHERE id=?", (f"2012-07-{y - 2009:02d} 10:00:00", a))
        old = con.execute("SELECT photo_id FROM faces WHERE id=?", (f,)).fetchone()[0]
        con.execute("UPDATE faces SET photo_id=? WHERE id=?", (a, f))
        con.execute("DELETE FROM photos WHERE id=?", (old,))
    pl = [r[0] for r in con.execute("SELECT id FROM photos WHERE taken LIKE '2012%' ORDER BY id")]
    for i, place in enumerate(("Paris, Ile-de-France, France", "Near Lyon, France", "Singapore")):
        con.execute("INSERT INTO photo_gps(photo_id, lat, lon, place) VALUES(?,1,1,?)", (pl[i], place))
    con.commit()
    con.close()
    return db_path, ids


def show(c, y):
    return get(c, f"/calendar?y={y}&best=1").get_data(as_text=True)


def part(html, title):
    """The text of one section."""
    m = re.search(rf'<h2 class="calh2">{title}</h2>(.*?)(?=<h2|<div class="cppl yout"|</main>)', html, re.S)
    return re.sub(r"<[^>]+>", " ", m.group(1)) if m else None


def test_a_year_in_photos(years):
    c = client_for(years[0])
    html = show(c, 2012)
    pairs = part(html, "Most often together")
    assert "Person A &amp; Person C" in pairs or "Person C &amp; Person A" in pairs
    assert "4 photos" in pairs
    assert "Person D" in part(html, "First photos with")
    assert "<b>3</b><span>towns" in html and "<b>2</b><span>countries" in html
    assert "<b>July</b><span>busiest month" in html
    assert part(html, "Back again") is None
    back = show(c, 2015)
    assert "after 5 years" in part(back, "Back again")
    then, now = re.findall(r'href="/calendar\?y=(\d+)&person=\d+" title="(?:last seen|back) in \d+"><img loading="lazy" src="/face/(\d+)', back)
    assert (then[0], now[0]) == ("2010", "2015") and then[1] != now[1]  # a face from each of the two years
    assert part(show(c, 2010), "First photos with") is None  # in the first year everyone is new


def test_someone_left_out_isnt_in_any_part(years):
    db_path, ids = years
    c = client_for(db_path)
    con = whoto.open_db(db_path)
    theirs = {r[0] for r in con.execute("SELECT photo_id FROM faces WHERE person_id=?", (ids["A"],))}
    con.close()
    pics = lambda h: {int(x) for x in re.findall(r'data-view="(\d+)"', h)}
    assert pics(show(c, 2012)) & theirs
    assert post(c, f"/api/person/{ids['A']}/yearout", {"out": 1}).get_json()["ok"]
    html = show(c, 2012)
    assert not pics(html) & theirs
    assert html.count("Person A") - html.count('"name": "Person A"') == 1 and "Left out" in html  # only where they can be put back
    post(c, f"/api/person/{ids['A']}/dissolve")
    post(c, "/api/undo")
    assert "Left out" in show(c, 2012)  # Undo keeps the choice
    post(c, f"/api/person/{ids['A']}/yearout", {"out": 0})
    assert pics(show(c, 2012)) & theirs


def test_the_people_page_offers_the_year_around_new_year(years, monkeypatch):
    from whoto.web import year
    monkeypatch.setattr(year, "CARD_MIN", 3)
    c = client_for(years[0])
    for day, want in (("2012-12-14", False), ("2012-12-15", True), ("2013-01-31", True), ("2013-02-01", False)):
        monkeypatch.setattr(year.time, "strftime", lambda f, *a, d=day: d)
        assert ("2012 in photos is ready" in get(c, "/").get_data(as_text=True)) == want, day
    monkeypatch.setattr(year.time, "strftime", lambda f, *a: "2012-12-20")
    c.set_cookie("year_seen", "2012", domain="127.0.0.1")
    assert "in photos is ready" not in get(c, "/").get_data(as_text=True)


def test_folded_groups_show_only_their_heading(family_library, monkeypatch):
    db_path, ids = family_library
    con = whoto.open_db(db_path)
    con.execute("UPDATE persons SET fav=1 WHERE id=?", (ids["A"],))
    con.execute("UPDATE persons SET name=NULL WHERE id IN (?,?)", (ids["E"], ids["F"]))
    con.commit()
    con.close()
    c = client_for(db_path)

    def look(fold, start=0):
        c.set_cookie("people_fold", fold, domain="127.0.0.1")
        h = get(c, f"/?start={start}").get_data(as_text=True)
        return re.findall(r'class="gsec(?: folded)?" data-sec="(\w+)"', h), re.findall(r'class="pcw" data-pid="\d+" data-sec="(\w+)"', h)
    every = ["fav", "named", "unnamed"]
    assert look("") == (every, ["fav"] + ["named"] * 3 + ["unnamed"] * 2)
    assert look("named") == (every, ["fav", "unnamed", "unnamed"])
    assert look("fav.unnamed") == (every, ["named"] * 3)
    assert look("fav.named.unnamed") == (every, [])
    assert look("fav", 3) == (["unnamed"], ["unnamed"] * 2)  # a later batch doesn't repeat the folded heading
    assert look("named", 1) == (["named", "unnamed"], ["unnamed"] * 2)
    assert look("nonsense")[0] == every
