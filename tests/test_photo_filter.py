"""The filter on Photos, and which photos have a date of their own."""
import os
import re
import time

import whoto
from conftest import client_for, get
from whoto.places import has_own_date, is_date, read_own_dates


def test_the_filter(family_library):
    path, ids = family_library
    db = whoto.open_db(path)
    every = {r[0] for r in db.execute("SELECT id FROM photos")}
    a, b, c_ = sorted(every)[:3]
    db.execute("UPDATE persons SET name=NULL WHERE id<>?", (ids["A"],))
    db.execute("INSERT INTO photos(id, path, mtime, size, taken, nfaces) VALUES(900, '/x/empty.jpg', 1, 1, '2011-01-01 10:00:00', 0)")
    db.execute("INSERT INTO photo_gps(photo_id, lat, lon, place) VALUES(?, 1, 2, 'X')", (a,))
    db.execute("UPDATE photos SET own_date=1")
    db.execute("UPDATE photos SET own_date=0 WHERE id IN (?,?)", (a, b))
    db.commit()
    whoto.metadata.change(db, [b], date="1999-01-01 00:00:00", caption="Hi")
    db.commit()
    named = {r[0] for r in db.execute("SELECT photo_id FROM faces WHERE person_id=?", (ids["A"],))}
    db.close()
    c = client_for(path)

    def shown(q):
        html = get(c, "/photos" + q).get_data(as_text=True)
        return {int(x) for x in re.findall(r'<a href="/photo/\d+" data-view="(\d+)"', html)}, html
    every.add(900)
    A, B = ids["A"], ids["B"]
    both = {r[0] for r in whoto.open_db(path).execute("SELECT photo_id FROM faces WHERE person_id=? INTERSECT SELECT photo_id FROM faces WHERE person_id=?", (A, B))}
    y = {r[0] for r in whoto.open_db(path).execute("SELECT id FROM photos WHERE taken LIKE '1999%'")}
    cases = (("", every), ("faces=named", named), ("faces=unnamed", every - named - {900}), ("faces=any", every - {900}), ("faces=none", {900}),
             ("place=yes", {a}), ("place=no", every - {a}), ("date=no", {a}), ("date=yes", every - {a}), ("date=none", set()), ("caption=yes", {b}),
             ("place=yes&date=no", {a}), ("place=yes&faces=none", set()), ("faces=nonsense&who=x&when=2010-99", every), (f"who={A}", named), (f"who={A}&who={B}", both),
             (f"who={A}&faces=none", named), ("at=X", {a}), ("at=Nowhere", every), ("when=1999", y), (f"who={A}&at=X", named & {a}), (f"who={A}&when=1999&caption=yes", named & y))
    facets = lambda q: get(c, "/api/photos/facets?" + q).get_json()
    for q, want in cases:
        got, html = shown("?" + q)
        assert got == want, q
        j = facets(q)
        assert j["total"] == len(want)
        # what each choice says it would leave
        parts = [x for x in q.split("&") if x and "nonsense" not in x and "who=x" not in x and "-99" not in x and "Nowhere" not in x]
        less = lambda *ks: [x for x in parts if x.split("=")[0] not in ks]
        size = lambda l: facets("&".join(l))["total"]
        for k, off in (("faces", ("who", "alone", "faces")), ("place", ("at", "place")), ("date", ("date", "when")), ("caption", ("caption",))):
            assert j[k] == {v: size(less(*off) + [f"{k}={v}"]) for v in j[k]}, (q, k)
        for i, _, _, n in j["who"]:
            assert n == size([x for x in less("faces") if x != f"who={i}"] + [f"who={i}"]), (q, i)
        for p, n in j["places"]:
            assert n == size(less("at", "place") + [f"at={p}"])
        for yy, n in j["years"]:
            assert n == size(less("when", "date") + [f"when={yy}"])
    html = shown(f"?who={A}&at=X&date=no")[1]
    chips = re.sub(r"<[^>]+>", " ", html.split('class="pbar"')[1].split("</main>")[0])
    assert "Person A" in chips and "Only the file’s date" in chips and "Clear all" in chips and f'href="/photos?who={A}&amp;date=no">×' in html
    assert "/photos?faces=any&sort=old" in shown("?faces=any")[1].replace("&amp;", "&") and "No photos fit" in shown("?place=yes&faces=none")[1]
    assert "file’s date" in get(c, f"/photo/{a}").get_data(as_text=True) and "its file’s date" not in get(c, f"/photo/{b}").get_data(as_text=True)


def test_files_that_cant_be_opened(library):
    db = whoto.open_db(library[0])
    for i, (size, err) in enumerate(((0, "UnidentifiedImageError: cannot identify image file"), (5000, "OSError: image file is truncated"), (5000, "OSError: Unsupported BMP pixel depth (0)"),
                                     (5000, "ValueError: <odd>"))):
        db.execute("INSERT INTO photos(path, mtime, size, taken, error) VALUES(?,1,?,'2011-01-01 10:00:00',?)", (f"/x/bad{i}.jpg", size, err))
    db.commit()
    db.close()
    c = client_for(library[0])
    html = get(c, "/unreadable").get_data(as_text=True)
    for t in ("The file is empty.", "the file is damaged", "isn’t really a photo", "&lt;odd&gt;"):
        assert t in html
    assert html.count('class="erow"') == 4 and re.search(r'/unreadable"><span>[^<]+</span><b>4</b>', get(c, "/photos").get_data(as_text=True))


def test_which_photos_have_their_own_date(tmp_path):
    from PIL import Image
    im = Image.new("RGB", (40, 30))
    ex = Image.Exif()
    ex[0x010F] = "Maker"
    ex.get_ifd(0x8769)[0x9003] = "2015:06:07 08:09:10"
    zero = Image.Exif()
    zero[0x010F] = "Maker"
    zero.get_ifd(0x8769)[0x9003] = "0000:00:00 00:00:00"
    files = {1: ex, 2: None, 3: zero, 4: ex}
    db = whoto.open_db(tmp_path / "l.db")
    t = 1.5e9
    for i, e in files.items():
        p = tmp_path / f"{i}.jpg"
        im.save(p, exif=e) if e else im.save(p)
        os.utime(p, (t, t))
        taken = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
        db.execute("INSERT INTO photos(id, path, mtime, size, taken) VALUES(?,?,?,1,?)", (i, str(p), t, "2015-06-07 08:09:10" if i == 4 else taken))
    db.execute("INSERT INTO photos(id, path, mtime, size, taken) VALUES(5, '/gone.jpg', ?, 1, '2017-07-14 02:40:00')", (t,))  # the file's date in another time zone
    os.remove(tmp_path / "4.jpg")  # needn't be opened: its date isn't the file's
    read_own_dates(db)
    assert [r[0] for r in db.execute("SELECT own_date FROM photos ORDER BY id")] == [1, 0, 0, 1, None]
    assert has_own_date(tmp_path / "1.jpg") and is_date("2019-02-03 10:00:00") and not is_date("0000-00-00 00:00:00") and not is_date(None)
    db.close()
