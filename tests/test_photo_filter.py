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
    for q, want in (("", every), ("?faces=named", named), ("?faces=unnamed", every - named - {900}), ("?faces=any", every - {900}), ("?faces=none", {900}),
                    ("?place=yes", {a}), ("?place=no", every - {a}), ("?date=no", {a}), ("?date=yes", every - {a}), ("?caption=yes", {b}),
                    ("?place=yes&date=no", {a}), ("?place=yes&faces=none", set()), ("?faces=nonsense", every)):
        got, html = shown(q)
        assert got == want, q
        # what each choice says it would leave
        for sel in re.findall(r'<select name="(\w+)".*?</select>', html):
            for v, n in re.findall(r'<option value="(\w+)"[^>]*>[^<]* · ([\d,]+)</option>', re.search(f'<select name="{sel}".*?</select>', html)[0]):
                rest = [x for x in q.lstrip("?").split("&") if x and not x.startswith(sel) and "nonsense" not in x]
                assert len(shown("?" + "&".join(rest + [f"{sel}={v}"]))[0]) == int(n)
    assert "/photos?faces=any&sort=old" in shown("?faces=any")[1].replace("&amp;", "&") and "No photos fit" in shown("?place=yes&faces=none")[1]
    assert "file’s date" in get(c, f"/photo/{a}").get_data(as_text=True) and "its file’s date" not in get(c, f"/photo/{b}").get_data(as_text=True)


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
