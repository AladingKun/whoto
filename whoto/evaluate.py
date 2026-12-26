"""How well does grouping work? Tests it on the faces you confirmed (python -m whoto evaluate).

Each test takes some confirmed faces' names away, updates the groups, and counts how many come back to the right
person. Everything happens in a temporary copy without names, file paths or pictures: the library is only read.

  random    some of each person's confirmed faces, picked at random. The easiest: other photos taken seconds
            apart may keep their names
  day       every face of the person from some of the days they were photographed
  year      every face of the person from one whole year: do people stay recognised as they change?
  unknown   people are forgotten altogether, a third at a time: do their faces stay out of the other named people?
  fresh     no names at all: how well does clustering alone separate people?
  effort    no names at all, and then the biggest groups are named one by one, as on Review: how much is sorted after 10,
            25, 50 and 100 of them? (The groups are updated after every 25.)
"""

import contextlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

import numpy as np

from .common import SIDE_TURN
from .db import _FACE_CACHE, get_settings, open_db
from .grouping import LOW_QUALITY, recluster


TESTS = ("random", "day", "year", "unknown", "fresh", "effort")
ANSWERS = (10, 25, 50, 100)  # effort: measured after this many
HIDE = 0.15          # random, day: this share of each person's confirmed faces or days is hidden
FOLDS = 3            # unknown: a run forgets one in this many people (3 runs: everyone once)
KEEP_AT_LEAST = 5    # a person always keeps this many confirmed faces (day, year)


def _copy(src_path, dst_path):
    """What grouping needs of a library, without names, paths or pictures."""
    if not Path(src_path).exists():
        sys.exit(f"No library at {src_path}.")
    with closing(sqlite3.connect(Path(src_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=60)) as src:
        with contextlib.redirect_stdout(io.StringIO()):  # its "Updating the library" is about the copy
            db = open_db(dst_path)
        try:
            src.execute("BEGIN")  # one moment of the library, also while Whoto is running
            db.executemany("INSERT INTO photos(id, path, taken) VALUES(?,?,?)", src.execute("SELECT id, 'photo ' || id, taken FROM photos"))
            db.executemany("INSERT INTO persons(id, name, locked, hidden) VALUES(?,?,?,?)", src.execute(
                "SELECT id, CASE WHEN name IS NULL THEN NULL ELSE 'person ' || id END, locked, hidden FROM persons"))
            db.executemany("INSERT INTO faces(id, photo_id, score, px, person_id, pinned, not_person, auto, turn) VALUES(?,?,?,?,?,?,?,?,?)",
                           src.execute("SELECT id, photo_id, score, px, person_id, pinned, not_person, auto, IFNULL(turn, 9) FROM faces"))
            db.executemany("INSERT INTO face_blobs(id, emb) VALUES(?,?)", src.execute("SELECT id, emb FROM face_blobs"))
            db.executemany("INSERT OR REPLACE INTO meta VALUES(?,?)", src.execute("SELECT k, v FROM meta WHERE k='cluster'"))
            # the labels as they are now: put back before every test
            db.execute("CREATE TABLE start_persons AS SELECT id, name, locked, hidden FROM persons")
            db.execute("CREATE TABLE start_faces AS SELECT id, person_id, pinned, not_person, auto FROM faces")
            db.execute("CREATE UNIQUE INDEX start_faces_id ON start_faces(id)")
            db.commit()
        except sqlite3.OperationalError as e:
            db.close()
            sys.exit(f"Can't read this library ({e}). If it's from an older Whoto, start Whoto once to update it.")
        except BaseException:
            db.close()
            raise
    return db


def _start_again(db):
    db.execute("DELETE FROM persons")
    db.execute("INSERT INTO persons(id, name, locked, hidden) SELECT id, name, locked, hidden FROM start_persons")
    db.execute("UPDATE faces SET (person_id, pinned, not_person, auto) = "
               "(SELECT person_id, pinned, not_person, auto FROM start_faces s WHERE s.id=faces.id)")


class _Labels:
    """The confirmed faces of named people (the right answers), and what the tests choose from."""

    def __init__(self, db, min_confirmed):
        rows = db.execute("SELECT f.id, f.person_id, f.pinned, h.taken, f.photo_id, f.score, f.px, f.turn FROM faces f "
                          "JOIN persons p ON p.id=f.person_id JOIN photos h ON h.id=f.photo_id WHERE p.name IS NOT NULL ORDER BY f.id").fetchall()
        self.id = np.array([r[0] for r in rows], np.int64)
        self.person = np.array([r[1] for r in rows], np.int64)
        self.conf = np.array([bool(r[2]) for r in rows], bool)
        # a photo without a date is a day of its own, and of no year
        self.day = np.array([(r[3] or "")[:10] or f"photo {r[4]}" for r in rows], dtype=object)
        self.year = np.array([(r[3] or "")[:4] for r in rows], dtype=object)
        score, px, turn = (np.array([r[i] for r in rows], np.float64) for i in (5, 6, 7))
        unclear, small, side = score < LOW_QUALITY, px < 40, turn < SIDE_TURN
        self.kinds = {"clear, facing the camera": ~(unclear | small | side), "unclear": unclear, "small": small, "side-on": side}
        ps, n = np.unique(self.person[self.conf], return_counts=True)
        ok = n >= min_confirmed
        self.people = ps[ok][np.argsort(-n[ok], kind="stable")].tolist()  # the most confirmed first

    def hidden(self, test, rng):
        """(faces to take the name from, which of them are scored), as masks."""
        hide = np.zeros(len(self.id), bool)
        for p in self.people:
            mine = self.person == p
            c = np.nonzero(mine & self.conf)[0]
            if test == "random":
                hide[rng.choice(c, max(1, int(len(c) * HIDE)), replace=False)] = True
                continue
            when = self.day if test == "day" else self.year
            ts, n = np.unique(when[c].astype(str), return_counts=True)
            left, want = len(c), max(1, int(len(ts) * HIDE)) if test == "day" else 1
            for i in rng.permutation(len(ts)).tolist():
                if want and ts[i] and left - n[i] >= KEEP_AT_LEAST:
                    # also the unconfirmed faces from then: the same moment would give the answer away
                    hide |= mine & (when == ts[i])
                    left, want = left - n[i], want - 1
        return hide, hide & self.conf


def _where(db, ids):
    """The person each face is in now (-1: none), and which people are named, merged or hidden ones."""
    at = dict(db.execute("SELECT id, IFNULL(person_id, -1) FROM faces").fetchall())
    return np.array([at[i] for i in ids.tolist()], np.int64), {r[0] for r in db.execute("SELECT id FROM persons WHERE locked=1")}


def _effort(db, lab, threshold, log):
    """Name the biggest unnamed group, again and again, as someone who knows everyone would. A group with no confirmed
    face in it is a stranger: hidden, which costs an answer too. Returns [(answers, share of the confirmed faces under
    the right name, that after updating the groups or None, strangers so far)]."""
    who = dict(zip(lab.id[lab.conf].tolist(), lab.person[lab.conf].tolist()))
    named, out, strangers = {}, [], 0  # the person's real id -> their person in this copy

    def right():
        at = {v: k for k, v in named.items()}
        return sum(at.get(p) == who[f] for f, p in db.execute("SELECT id, person_id FROM faces WHERE person_id IS NOT NULL") if f in who) / len(who)
    for n in range(1, max(ANSWERS) + 1):
        g = db.execute("SELECT p.id FROM persons p JOIN faces f ON f.person_id=p.id JOIN photos h ON h.id=f.photo_id WHERE p.name IS NULL AND "
                       "p.hidden=0 GROUP BY p.id HAVING COUNT(DISTINCT f.photo_id)>10 AND COUNT(DISTINCT substr(h.taken, 1, 10))>1 "  # as on Review
                       "ORDER BY COUNT(DISTINCT f.photo_id) DESC, p.id LIMIT 1").fetchone()
        if not g:
            break
        seen = [who[r[0]] for r in db.execute("SELECT id FROM faces WHERE person_id=?", (g[0],)) if r[0] in who]
        if not seen:
            strangers += 1
            db.execute("UPDATE persons SET hidden=1, locked=1 WHERE id=?", (g[0],))
        else:
            ps, c = np.unique(seen, return_counts=True)
            p = int(ps[c.argmax()])  # who most of it is
            if p in named:  # a name used before: the two are merged
                db.execute("UPDATE faces SET person_id=? WHERE person_id=?", (named[p], g[0]))
                db.execute("DELETE FROM persons WHERE id=?", (g[0],))
            else:
                named[p] = g[0]
                db.execute("UPDATE persons SET name=?, locked=1 WHERE id=?", (f"person {p}", g[0]))
        if n in ANSWERS or n % 25 == 0:
            before, after = right(), None
            if n % 25 == 0:
                db.commit()
                recluster(db, threshold=threshold)
                after = right()
            if n in ANSWERS:
                out.append((n, before, after, strangers))
                log(f"effort: {n} answers, {100 * (after if after is not None else before):.1f}% sorted")
    return out


def _bcubed(truth, got):
    """BCubed precision (are the faces grouped with a face the same person?) and recall (are the person's faces
    grouped with it?), averaged over the faces. A face in no group (-1) is a group of its own."""
    got = np.where(got < 0, -1 - np.arange(len(got)), got)
    _, t, nt = np.unique(truth, return_inverse=True, return_counts=True)
    _, g, ng = np.unique(got, return_inverse=True, return_counts=True)
    _, b, nb = np.unique(t.astype(np.int64) * len(ng) + g, return_inverse=True, return_counts=True)
    return float((nb[b] / ng[g]).mean()), float((nb[b] / nt[t]).mean())


def evaluate(db_path, tests=TESTS, trials=3, seed=0, threshold=None, min_confirmed=10, log=lambda m: None):
    """Run the tests on a temporary copy of the library. Returns the results as a dict (numbers only: no names)."""
    folder = Path(tempfile.mkdtemp(prefix="whoto-evaluate-"))
    before, db, tmp = set(threading.enumerate()), None, folder / "library.db"
    try:
        log("Copying what grouping needs (your library is only read) ...")
        db = _copy(db_path, tmp)
        st = get_settings(db)
        lab = _Labels(db, min_confirmed)
        out = {"faces": db.execute("SELECT COUNT(*) FROM faces").fetchone()[0], "confirmed": int(lab.conf.sum()),
               "people": len(lab.people), "threshold": threshold if threshold is not None else st["threshold"],
               "seed": seed, "min_confirmed": min_confirmed, "tests": {}}
        if len(lab.people) < 2:
            sys.exit(f"This needs at least 2 named people with {min_confirmed} or more confirmed faces each "
                     f"(there {'is' if len(lab.people) == 1 else 'are'} {len(lab.people)}). Confirm more faces, or use --min-confirmed.")
        for test in tests:
            if test == "effort":
                _start_again(db)
                db.execute("UPDATE faces SET person_id=NULL, pinned=0, auto=0, not_person=NULL")
                db.execute("DELETE FROM persons")
                db.commit()
                recluster(db, threshold=out["threshold"])
                out["tests"][test] = {"runs": 1, "faces": int(lab.conf.sum()), "answers": _effort(db, lab, out["threshold"], log)}
                continue
            runs = []
            for k in range(1 if test == "fresh" else trials):  # fresh has nothing random in it
                t0 = time.time()
                rng = np.random.default_rng([seed, k, TESTS.index(test)])
                _start_again(db)
                if test == "fresh":
                    db.execute("UPDATE faces SET person_id=NULL, pinned=0, auto=0, not_person=NULL")
                    db.execute("DELETE FROM persons")
                    scored = lab.conf
                elif test == "unknown":
                    # everyone gets a turn, the most confirmed first: a few picked at random easily miss the relatives
                    # who look alike, and those are the ones that matter
                    folds = min(max(FOLDS, trials), len(lab.people))
                    gone = np.array(lab.people)[(seed + k) % folds::folds]
                    ps = [(int(p),) for p in gone]
                    db.executemany("UPDATE faces SET person_id=NULL, pinned=0, auto=0 WHERE person_id=?", ps)
                    db.executemany("UPDATE faces SET not_person=NULL WHERE not_person=?", ps)
                    db.executemany("DELETE FROM persons WHERE id=?", ps)
                    scored = lab.conf & np.isin(lab.person, gone)
                else:
                    hide, scored = lab.hidden(test, rng)
                    db.executemany("UPDATE faces SET person_id=NULL, pinned=0, auto=0 WHERE id=?", [(i,) for i in lab.id[hide].tolist()])
                db.commit()
                if not scored.any():
                    continue
                recluster(db, threshold=out["threshold"])
                got, named = _where(db, lab.id[scored])
                runs.append((scored, got, np.isin(got, list(named)) if named else np.zeros(len(got), bool)))
                log(f"{test}, run {k + 1}: {int(scored.sum()):,} faces, {time.time() - t0:.0f}s")
            if runs:
                out["tests"][test] = _score(test, lab, runs)
        return out
    finally:
        for t in set(threading.enumerate()) - before:  # the face cache is saved in the background: let it finish
            t.join(60)
        if db is not None:
            db.close()
        for key in [k for k in _FACE_CACHE if k == tmp or (isinstance(k, tuple) and tmp in k)]:
            _FACE_CACHE.pop(key, None)
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            log(f"Couldn't delete the temporary folder {folder}: you can delete it.")


def _score(test, lab, runs):
    truth = np.concatenate([lab.person[s] for s, _, _ in runs])
    got = np.concatenate([g for _, g, _ in runs])
    named = np.concatenate([m for _, _, m in runs])
    n = len(truth)
    if test == "fresh":
        p, r = _bcubed(truth, got)
        # for each person: how many groups they were split into, and how much of them the biggest one holds
        parts = [np.unique(g[g >= 0], return_counts=True)[1] for g in (got[truth == q] for q in lab.people)]
        big = [c.max() / (truth == q).sum() if len(c) else 0 for q, c in zip(lab.people, parts)]
        return {"runs": 1, "faces": n, "precision": p, "recall": r, "f1": 2 * p * r / (p + r), "in_a_group": float((got >= 0).mean()),
                "groups_per_person": {"median": float(np.median([len(c) for c in parts])), "most": max(len(c) for c in parts)},
                "biggest_group_share": float(np.mean(big))}
    right, wrong = named & (got == truth), named & (got != truth)

    def part(m):
        return {"faces": int(m.sum()), "right": int(right[m].sum()), "wrong": int(wrong[m].sum()), "unplaced": int((~named)[m].sum())}
    res = {"runs": len(runs), **part(np.ones(n, bool)),
           "each_run": [{"faces": len(g), "right": int((m & (g == lab.person[s])).sum()), "wrong": int((m & (g != lab.person[s])).sum())}
                        for s, g, m in runs],
           "kinds": {k: part(np.concatenate([v[s] for s, _, _ in runs])) for k, v in lab.kinds.items()}}
    # each person counting the same, however many photos they're in
    res["right_per_person"] = float(np.mean([right[truth == p].mean() for p in np.unique(truth)]))
    res["wrong_per_person"] = float(np.mean([wrong[truth == p].mean() for p in np.unique(truth)]))
    pairs, cnt = np.unique(np.stack([truth[wrong], got[wrong]], 1), axis=0, return_counts=True)
    res["mixups"] = [[int(a), int(b), int(c)] for (a, b), c in sorted(zip(pairs.tolist(), cnt.tolist()), key=lambda x: -x[1])[:10]]
    return res


def report(res, names=None):
    """The results as text. names: {person id: name}, to list who was mixed up with whom."""
    pct = lambda a, b: f"{100 * a / b:.2f}%" if b else "-"
    out = [f"{res['faces']:,} faces, {res['confirmed']:,} confirmed; {res['people']} people with {res['min_confirmed']} or more. "
           f"Threshold {res['threshold']}, seed {res['seed']}.", ""]
    T = res["tests"]
    hid = [t for t in ("random", "day", "year") if t in T]
    if hid:
        out += ["Hidden faces: did they come back to the right person?",
                f"  {'':<26}{'faces':>8}{'right':>10}{'wrong':>10}{'unplaced':>10}{'right, per person':>20}"]
        for t in hid:
            r = T[t]
            out.append(f"  {t + ' (' + str(r['runs']) + ' runs)':<26}{r['faces']:>8,}{pct(r['right'], r['faces']):>10}{pct(r['wrong'], r['faces']):>10}"
                       f"{pct(r['unplaced'], r['faces']):>10}{100 * r['right_per_person']:>19.2f}%")
            for k, v in r["kinds"].items():
                if v["faces"]:
                    out.append(f"    {k:<24}{v['faces']:>8,}{pct(v['right'], v['faces']):>10}{pct(v['wrong'], v['faces']):>10}{pct(v['unplaced'], v['faces']):>10}")
        out.append("")
    if "unknown" in T:
        r = T["unknown"]
        out += [f"Forgotten people ({r['runs']} runs, {r['faces']:,} faces): {pct(r['wrong'], r['faces'])} wrongly joined someone else who has a name "
                f"({100 * r['wrong_per_person']:.2f}% on average per person).", ""]
    if "fresh" in T:
        r = T["fresh"]
        out += [f"Clustering alone ({r['faces']:,} confirmed faces, no names): BCubed precision {100 * r['precision']:.2f}%, "
                f"recall {100 * r['recall']:.2f}%, F1 {100 * r['f1']:.2f}%; {100 * r['in_a_group']:.1f}% of them in a group.",
                f"  Each person is split into {r['groups_per_person']['median']:g} groups (median; at most {r['groups_per_person']['most']:,}). "
                f"The biggest holds {100 * r['biggest_group_share']:.0f}% of their faces on average.", ""]
    if "effort" in T:
        out.append("Starting without names, naming the biggest group each time: confirmed faces under the right name")
        out += [f"  after {n:>3} answers: {100 * (b if a is None else a):.1f}%" + (f" ({s} of them strangers)" if s else "") for n, b, a, s in T["effort"]["answers"]]
        out.append("")
    if names is not None:
        for t, r in T.items():
            if r.get("mixups"):
                out.append(f"Mixed up most ({t}):")
                out += [f"  {names.get(a) or 'a group'} put with {names.get(b) or 'a group'}: {c:,}" for a, b, c in r["mixups"]]
    return "\n".join(out).rstrip()


def cmd_evaluate(args):
    tests = [t.strip() for t in args.tests.split(",") if t.strip()]
    if not tests or any(t not in TESTS for t in tests):
        sys.exit(f"--tests takes any of: {', '.join(TESTS)}")
    res = evaluate(args.db, tests, max(1, args.trials), args.seed, args.threshold, max(2, args.min_confirmed), log=lambda m: print(m, flush=True))
    names = None
    if args.names:
        with closing(sqlite3.connect(Path(args.db).resolve().as_uri() + "?mode=ro", uri=True, timeout=60)) as c:
            names = dict(c.execute("SELECT id, name FROM persons"))
    print("\n" + report(res, names))
    if args.json:
        with open(os.path.abspath(args.json), "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1)
        print(f"\nSaved {args.json} (numbers only, no names).")
