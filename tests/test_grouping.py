"""Grouping: the maths behind "who is who" gives the right answers, and the fast versions give exactly what the
plain versions give."""
import numpy as np
import pytest

import whoto
from conftest import make_library, person_of


def unit(rng, n, d=64):
    E = rng.normal(size=(n, d)).astype(np.float32)
    return E / np.linalg.norm(E, axis=1, keepdims=True)


def test_knn_matches_brute_force():
    rng = np.random.default_rng(0)
    E = unit(rng, 700)
    idx, sim = whoto.knn(E, 5)  # under 5,000 faces: always the CPU
    S = E @ E.T
    np.fill_diagonal(S, -2)
    for i in range(0, 700, 37):
        assert set(idx[i].tolist()) == set(np.argsort(-S[i])[:5].tolist())
        assert np.allclose(np.sort(sim[i]), np.sort(S[i][idx[i]]), atol=1e-5)


def test_topk_matches_brute_force_and_is_sorted():
    rng = np.random.default_rng(1)
    Q, D = unit(rng, 300), unit(rng, 900)
    top_i, top_s = whoto._topk(Q, D, 7)
    S = Q @ D.T
    assert np.array_equal(top_i, np.argsort(-S, axis=1, kind="stable")[:, :7]) or \
        np.allclose(top_s, -np.sort(-S, axis=1)[:, :7], atol=1e-5)
    assert (np.diff(top_s, axis=1) <= 1e-6).all()  # best first


# The original "around the same time" matcher (commit 4661480). The fast one must give the same answers.
def _near_time_match_reference(E, faces, aidx, Lp, years, notp, thr, chunk=512):
    bar = thr - (0.5 - whoto.NEAR_BAR)
    people = np.unique(Lp)
    cols = [np.nonzero(Lp == p)[0] for p in people]
    TA = years[aidx]
    hit = np.zeros(len(faces), bool)
    hp = np.full(len(faces), -1, np.int64)
    hs = np.zeros(len(faces), np.float32)
    for c0 in range(0, len(faces), chunk):
        f = faces[c0:c0 + chunk]
        ty = years[f]
        S = E[f] @ E[aidx].T
        S[f[:, None] == aidx[None, :]] = -2
        close = np.abs(ty[:, None] - TA[None, :]) <= whoto.NEAR_YEARS
        best_any = np.full((len(f), len(people)), -2, np.float32)
        best_near = np.full((len(f), len(people)), -2, np.float32)
        for j, cj in enumerate(cols):
            s = S[:, cj]
            best_any[:, j] = s.max(1)
            sn = np.where(close[:, cj], s, -2)
            if sn.shape[1] >= 2:
                two = -np.partition(-sn, 1, axis=1)[:, :2]
                best_near[:, j] = np.where(two[:, 1] > -2, two.mean(1), two[:, 0] - 0.05)
            else:
                best_near[:, j] = sn[:, 0] - 0.05
        rej = notp[f][:, None] == people[None, :]
        best_near[rej] = -2
        j = best_near.argmax(1)
        v = best_near[np.arange(len(f)), j]
        other = best_any.copy()
        other[np.arange(len(f)), j] = -2
        ok = (v >= bar) & (v >= other.max(1) + whoto.NEAR_MARGIN)
        hit[c0:c0 + chunk], hp[c0:c0 + chunk], hs[c0:c0 + chunk] = ok, people[j], v
    return hit, hp[hit], hs[hit]


@pytest.mark.parametrize("trial", range(40))
def test_near_time_match_equals_reference(trial):
    rng = np.random.default_rng(trial)
    n = int(rng.integers(200, 2500))
    E = rng.normal(size=(n, 16)).astype(np.float32)
    if trial % 3 == 0:
        E = np.round(E)  # coarse: many exact ties
    E = (E / (np.linalg.norm(E, axis=1, keepdims=True) + 1e-9)).astype(np.float32)
    aidx = np.sort(rng.choice(n, int(rng.integers(5, n // 2)), replace=False))
    Lp = rng.integers(0, int(rng.integers(1, 40)), size=len(aidx))  # some people with one trusted face
    faces = rng.choice(n, int(rng.integers(10, n)), replace=False)
    years = rng.uniform(2000, 2010, n)
    years[rng.random(n) < 0.2] = np.nan  # photos without a date
    if trial % 4 == 0:
        years = np.round(years)  # exactly NEAR_YEARS apart
    notp = np.where(rng.random(n) < 0.1, rng.integers(0, 40, n), -1)
    thr = 0.5 if trial % 2 else 0.1
    a = _near_time_match_reference(E, faces, aidx, Lp, years, notp, thr, chunk=97)
    b = whoto._near_time_match(E, faces, aidx, Lp, years, notp, thr, chunk=97)
    assert np.array_equal(a[0], b[0])
    assert np.array_equal(a[1], b[1])
    assert np.allclose(a[2], b[2], atol=1e-6)


def test_recluster_finds_each_person_and_is_stable(tmp_path):
    db_path, faces = make_library(tmp_path)
    groups = [{person_of(db_path, f) for f in fs} for fs in faces.values()]
    assert all(len(g) == 1 and None not in g for g in groups), "each person's faces in one group"
    assert len({next(iter(g)) for g in groups}) == 3, "three different groups"
    db = whoto.open_db(db_path)
    before = dict(db.execute("SELECT id, person_id FROM faces").fetchall())
    whoto.recluster(db)
    assert dict(db.execute("SELECT id, person_id FROM faces").fetchall()) == before, "grouping again changes nothing"
    db.close()


def test_recluster_keeps_named_people(tmp_path):
    db_path, faces = make_library(tmp_path)
    db = whoto.open_db(db_path)
    pid = db.execute("SELECT person_id FROM faces WHERE id=?", (faces[0][0],)).fetchone()[0]
    db.execute("UPDATE persons SET name='Ann', locked=1 WHERE id=?", (pid,))
    db.commit()
    whoto.recluster(db)
    named = db.execute("SELECT person_id FROM faces WHERE id IN (%s)" % ",".join(map(str, faces[0]))).fetchall()
    assert {r[0] for r in named} == {pid}
    assert db.execute("SELECT name FROM persons WHERE id=?", (pid,)).fetchone()[0] == "Ann"
    db.close()


def test_recluster_reports_progress(tmp_path):
    db_path, _ = make_library(tmp_path)
    db = whoto.open_db(db_path)
    steps = []
    whoto.recluster(db, progress=steps.append)
    db.close()
    assert steps and any("Loading faces" in s for s in steps)


# ---- joining groups ----------------------------------------------------------------------------------------

def _two_groups(cos, n=20):
    """Two tight groups of n faces whose middles are `cos` alike. -> (embeddings, labels)"""
    rng = np.random.default_rng(1)
    a, b = np.linalg.qr(rng.normal(size=(512, 2)))[0].T
    E = np.concatenate([np.tile(a, (n, 1)), np.tile(cos * a + np.sqrt(1 - cos ** 2) * b, (n, 1))]) + rng.normal(scale=0.01, size=(2 * n, 512))
    return (E / np.linalg.norm(E, axis=1, keepdims=True)).astype(np.float32), np.repeat([5, 9], n)


def test_groups_of_the_same_person_are_joined():
    E, lab = _two_groups(0.8)
    out = whoto.join_groups(E, lab, np.arange(40), np.ones(40), 0.5)
    assert len(set(out.tolist())) == 1
    assert lab.tolist() == [5] * 20 + [9] * 20, "the labels passed in aren't changed"


def test_groups_that_only_look_a_bit_alike_stay_apart():
    E, lab = _two_groups(0.55)  # above the bar for two faces, not for two groups
    assert whoto.join_groups(E, lab, np.arange(40), np.ones(40), 0.5).tolist() == lab.tolist()


def test_groups_seen_together_in_photos_stay_apart():
    """Twins: side by side in photos, so two people however alike."""
    E, lab = _two_groups(0.8)
    photo = np.r_[np.arange(20), np.arange(20)]
    assert whoto.join_groups(E, lab, photo, np.ones(40), 0.5).tolist() == lab.tolist()


def test_groups_too_small_to_be_a_person_are_not_joined():
    E, lab = _two_groups(0.8, n=2)
    assert whoto.join_groups(E, lab, np.arange(4), np.ones(4), 0.5).tolist() == lab.tolist()


# ---- unclear, side-on and small faces ------------------------------------------------------------------------

@pytest.mark.parametrize("score, px, turn, relative, joins", [
    (0.70, 120, 9, False, True), (0.90, 120, 0.1, False, True), (0.90, 30, 9, False, True),  # unclear, side-on, small
    (0.90, 120, 9, False, False),  # a clear face has to reach the usual bar
    (0.70, 120, 9, True, False)])  # someone else named is nearly as close: not sure enough
def test_hard_faces_join_at_a_lower_bar_if_nobody_else_is_close(tmp_path, score, px, turn, relative, joins):
    db_path, faces = make_library(tmp_path)
    db = whoto.open_db(db_path)
    Q = np.linalg.qr(np.random.default_rng(5).normal(size=(512, 3)))[0].T
    put = lambda f, v: db.execute("UPDATE face_blobs SET emb=? WHERE id=?", ((v / np.linalg.norm(v)).astype(np.float16).tobytes(), f))
    who = {p: person_of(db_path, faces[p][0]) for p in (0, 1)}
    for p in (0, 1):
        db.execute("UPDATE persons SET name=?, locked=1 WHERE id=?", (f"Person {p}", who[p]))
        db.execute("UPDATE faces SET pinned=1 WHERE person_id=?", (who[p],))
        for f in faces[p]:
            put(f, Q[p])
    f = faces[2][0]
    b = 0.40 if relative else 0.0
    put(f, 0.46 * Q[0] + b * Q[1] + np.sqrt(1 - 0.46 ** 2 - b ** 2) * Q[2])  # 0.46 like person 0: under the usual 0.5
    db.execute("UPDATE faces SET score=?, px=?, turn=?, person_id=NULL WHERE id=?", (score, px, turn, f))
    db.execute("UPDATE photos SET taken='1980-01-01 12:00:00' WHERE id=(SELECT photo_id FROM faces WHERE id=?)", (f,))  # no help from the date
    db.commit()
    whoto.drop_face_cache(db)  # faces were changed in place
    whoto.recluster(db)
    r = db.execute("SELECT person_id, auto FROM faces WHERE id=?", (f,)).fetchone()
    db.close()
    assert (r[0] == who[0]) == joins
    assert not joins or r[1] == 1, "added by Whoto: not trusted"


# ---- relatives who look alike --------------------------------------------------------------------------------

@pytest.mark.parametrize("alike, joins", [(0.56, False), (0.75, True)])
def test_an_unnamed_look_alike_is_not_pulled_into_a_named_person(tmp_path, alike, joins):
    """Every face of the unnamed group is over the usual bar with the named person (0.56 > 0.5). It only joins if the group
    as a whole clearly matches."""
    db_path, faces = make_library(tmp_path, people=2, faces_each=10)
    db = whoto.open_db(db_path)
    a, b = np.linalg.qr(np.random.default_rng(5).normal(size=(512, 2)))[0].T
    rng = np.random.default_rng(6)
    for p, mid in ((0, a), (1, alike * a + np.sqrt(1 - alike ** 2) * b)):
        for f in faces[p]:
            v = mid + rng.normal(scale=0.003, size=512)
            db.execute("UPDATE face_blobs SET emb=? WHERE id=?", ((v / np.linalg.norm(v)).astype(np.float16).tobytes(), f))
    named = db.execute("SELECT person_id FROM faces WHERE id=?", (faces[0][0],)).fetchone()[0]
    db.execute("UPDATE persons SET name='Ann', locked=1 WHERE id=?", (named,))
    db.execute("UPDATE faces SET pinned=1 WHERE person_id=?", (named,))
    db.commit()
    whoto.drop_face_cache(db)
    whoto.recluster(db)
    got = {r[0] for r in db.execute(f"SELECT person_id FROM faces WHERE id IN ({','.join(map(str, faces[1]))})")}
    assert len(got) == 1 and None not in got, "one group either way"
    assert (got == {named}) == joins
    if not joins:
        assert (min(named, *got), max(named, *got)) in {tuple(sorted(x[:2])) for x in whoto.find_suggestions(db)}, "Same person? asks"
    db.close()
