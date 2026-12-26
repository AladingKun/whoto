"""Similar photos next to each other: which one is best and why, and which ones are much blurrier."""
import cv2
import numpy as np

import whoto
from conftest import client_for, get
from test_moments import lib  # noqa: F401  (a fixture)
from whoto import moments as M
from whoto import quality as Q


def scene(seed=1, w=1600, h=1200):
    """A picture with something to see at every size."""
    r, im = np.random.default_rng(seed), np.zeros((h, w, 3), np.float32) + 110
    for n in (6, 25, 100, 400):
        im += cv2.resize(r.normal(0, 14, (n * 3 // 4, n, 3)).astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
    return np.clip(im, 0, 255).astype(np.uint8)


def shaken(im, k):
    m = np.zeros((k, k), np.float32)
    m[k // 2] = 1 / k
    return cv2.filter2D(im, -1, m)


P = lambda i, w=4000, h=3000, lat=None: {"id": i, "width": w, "height": h, "lat": lat}
FACE = (.4, .3, .6, .6)


def test_much_blurrier_than_the_others():
    im = scene()
    q = {1: Q.measure(im), 2: Q.measure(np.roll(im, 30, 1)), 3: Q.measure(shaken(im, 25))}
    r = Q.compare([P(1), P(2), P(3)], q, {})
    assert r["blurry"] == {3} and r["best"] is None, "the other two are as good as each other"
    r = Q.compare([P(1), P(3)], q, {})
    assert (r["best"], r["why"], r["blurry"]) == (1, ["Sharpest"], {3})
    # all of them soft: fog, or an old scan. None of them is called blurry
    soft = {i: Q.measure(cv2.GaussianBlur(np.roll(im, 9 * i, 1), (0, 0), 6)) for i in (1, 2)}
    assert Q.compare([P(1), P(2)], soft, {})["blurry"] == set()
    # a darker shot of the same is neither blurry nor best, and the other one isn't called sharper
    dark = (im * .35).astype(np.uint8)
    r = Q.compare([P(1), P(2)], {1: Q.measure(im), 2: Q.measure(dark)}, {})
    assert r["blurry"] == set() and r["best"] == 1 and r["why"] == ["Best light"], r
    # the same picture small isn't sharper than the big one
    assert Q.measure(cv2.resize(im, (400, 300), interpolation=cv2.INTER_AREA))[0] <= Q.measure(im)[0]


def test_the_face_counts_more_than_the_background():
    im, h, w = scene(), 1200, 1600
    y, x = slice(int(.3 * h), int(.6 * h)), slice(int(.4 * w), int(.6 * w))
    soft = cv2.GaussianBlur(im, (0, 0), 8)
    portrait, missed = soft.copy(), im.copy()
    portrait[y, x], missed[y, x] = im[y, x], soft[y, x]  # the background blurred on purpose; the focus on the background
    q = {1: Q.measure(portrait, [FACE]), 2: Q.measure(missed, [FACE])}
    r = Q.compare([P(1), P(2)], q, {1: [(None, .8)], 2: [(None, .8)]})
    assert r["best"] == 1 and r["why"][0] == "Sharpest faces" and 1 not in r["blurry"]


def test_reasons_are_true_and_people_are_not_lost():
    same = (100., 100., 100., 100., 1.)
    q = {1: same, 2: same, 3: (90., 90., 90., 90., 1.)}
    A, B, C = (7, .9), (8, .9), (9, .9)
    r = Q.compare([P(1), P(2), P(3)], q, {1: [A, B], 2: [A], 3: [C]}, {7: "Anna", 8: "Ben", 9: "Carla"})
    assert r["best"] == 1 and r["why"] == ["Most faces"] and r["also"] == {3: 9}
    assert Q.compare([P(1), P(3)], q, {1: [A, B], 3: [C]}, {7: "Anna"})["also"] == {}, "someone without a name isn't a reason"
    assert Q.compare([P(1), P(2)], q, {})["best"] is None and Q.compare([P(1), P(2, 2000, 1500)], q, {})["why"] == ["Most pixels"]
    dark = {1: same, 2: (*same[:4], .3)}
    assert Q.compare([P(1), P(2)], dark, {})["why"] == ["Best light"]
    assert Q.compare([P(1), P(4)], q, {}) is None, "not measured yet"


def test_measuring_a_library(lib):  # noqa: F811
    path, db, ids, f = lib
    im = scene()
    for n, k in (("a1", 0), ("a2", 0), ("a3", 31)):
        cv2.imwrite(str(f / f"{n}.jpg"), shaken(im, k) if k else im[:, ::-1] if n == "a2" else im)
        st = (f / f"{n}.jpg").stat()
        db.execute("UPDATE photos SET size=?, mtime=?, width=1600, height=1200 WHERE id=?", (st.st_size, st.st_mtime, ids[n]))
    db.execute("DELETE FROM photos WHERE id=?", (ids["a2"],))
    db.commit()
    said = []
    assert Q.measure_moments(db, stop=lambda: True) is False and not db.execute("SELECT 1 FROM photo_quality").fetchone()
    assert Q.measure_moments(db, lambda *a: said.append(a)) and said[0][0] == "Comparing similar photos: 0 of 4"
    assert not db.execute(Q.TODO).fetchall(), "each one once"
    g = [x for x in M.moments(db) if x["photos"][0]["id"] == ids["a1"]]
    (r,), _ = Q.judge_moments(db, g)
    assert r["best"] == ids["a1"] and r["blurry"] == {ids["a3"]}
    html = get(client_for(path), "/cleanup/similar").get_data(as_text=True)
    assert "★ Recommended" in html and "Much blurrier" in html and html.count('data-pick="1"') == 1 and 'class="clc out"' not in html
    db.execute("UPDATE photos SET mtime=mtime+9 WHERE id=?", (ids["a3"],))
    assert len(db.execute(Q.TODO).fetchall()) == 1 and Q.judge_moments(db, g)[0] == [None], "a changed file is measured again"


def test_blurry_by_itself():
    im = scene()
    soft = lambda s: cv2.GaussianBlur(im, (0, 0), s)
    assert Q.softness(im) < Q.SOFT and Q.softness(soft(7)) > Q.SOFT
    portrait = soft(9)
    portrait[300:900, 500:1100] = im[300:900, 500:1100]
    assert Q.softness(portrait) < Q.SOFT, "a background that's blurred on purpose"
    noisy = np.clip(soft(1) + np.random.default_rng(1).normal(0, 8, im.shape), 0, 255).astype(np.uint8)
    assert Q.softness(noisy) < Q.SOFT and Q.softness(np.full((900, 1200, 3), 120, np.uint8)) is None, "noise, and nothing to go by"


def test_looking_for_blurry_photos(tmp_path):
    from pathlib import Path
    from PIL import Image
    from conftest import post
    path = tmp_path / "l.db"
    db = whoto.open_db(path)
    im = scene()
    kinds = {1: im, 2: cv2.GaussianBlur(im, (0, 0), 8), 3: cv2.GaussianBlur(im, (0, 0), 8), 4: cv2.GaussianBlur((im * .1).astype(np.uint8), (0, 0), 8), 5: cv2.GaussianBlur(im, (0, 0), 9), 6: cv2.GaussianBlur(im, (0, 0), 8)}
    for i, x in kinds.items():
        f = tmp_path / f"{i}.jpg"
        Image.fromarray(x).save(f, quality=95)
        s = Path(f).stat()
        db.execute("INSERT INTO photos(id, path, size, mtime, taken, width, height, own_date) VALUES(?,?,?,?,?,1600,1200,1)", (i, str(f), s.st_size, s.st_mtime, "1985-01-01 10:00:00" if i == 5 else f"201{i}-01-01 10:00:00"))
    db.commit()
    said = []
    assert Q.measure_blur(db, lambda *a: said.append(a)) and said and not db.execute(Q.BLUR_TODO).fetchall()
    assert Q.possibly_blurry(db) == {2, 3, 6}, "not the sharp one, the dark one, or the old scan"
    c = client_for(path)
    html = lambda u: get(c, u).get_data(as_text=True)
    post(c, "/api/photos/favorite", {"ids": [3], "favorite": True})
    page = html("/photos?blur=1")
    assert 'data-view="2"' in page and 'data-view="6"' in page and not any(f'data-view="{i}"' in page for i in (1, 3, 4, 5)), "a favourite isn't suggested"
    r = post(c, "/api/cleanup/fine", {"ids": [2]}).get_json()
    assert r["label"] == "Kept 1 photo" and 'data-view="2"' not in html("/photos?blur=1")
    post(c, "/api/undo", {})
    assert 'data-view="2"' in html("/photos?blur=1")
    assert Q.measure_blur(db, stop=lambda: True) and "error" in post(c, "/api/cleanup/fine", {"ids": []}).get_json()
    db.close()


def test_side_by_side(lib):  # noqa: F811
    path, db, *_ = lib
    M.find_moments(db, path)
    Q.measure_moments(db)
    c = client_for(path)
    groups = M.moments(db, [])
    page = get(c, "/cleanup/compare").get_data(as_text=True)
    assert f"Group 1 of {len(groups)}" in page and "/cleanup/compare" in get(c, "/cleanup/similar").get_data(as_text=True)
    last = groups[-1]["photos"]
    page = get(c, f"/cleanup/compare?g={last[-1]['id']}").get_data(as_text=True)
    assert f"Group {len(groups)} of {len(groups)}" in page and page.count('class="clc keep"') == len(last) and 'data-next=""' in page
    assert "Group 1 of" in get(c, "/cleanup/compare?g=99999&show=nonsense").get_data(as_text=True)
