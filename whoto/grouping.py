"""Grouping faces into people: closest look-alikes, Chinese whispers, and Update groups."""

import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import onnxruntime as ort

from .albums import person_gone
from .backups import make_backup
from .common import SIDE_TURN
from .db import face_data, face_state, get_settings, open_db
from .images import fill_turns
from . import device
from .models import pick_providers


class _Log:
    """Step-by-step progress for long jobs: '[ 12s] message', with in-place counters."""

    def __init__(self, on, report=None):
        self.on, self.t0, self._last, self.report = on, time.time(), 0.0, report  # report(msg): shown on the page

    def step(self, msg):
        if self.on:
            print(f"\r  [{time.time() - self.t0:5.0f}s] {msg}" + " " * 10, flush=True)
        if self.report:
            self.report(msg)

    def tick(self, msg, every=0.5):
        now = time.time()
        if (self.on or self.report) and now - self._last >= every:
            self._last = now
            if self.on:
                print(f"\r  [{now - self.t0:5.0f}s] {msg}" + " " * 10, end="", flush=True)
            if self.report:
                self.report(msg)


def _knn_gpu(E, k, log=None, rows=2048, D=None, msg="Finding each face's closest look-alikes"):
    """knn on a GPU: a tiny MatMul + TopK model run with onnxruntime, on NVIDIA (CUDA) or any GPU on Windows
    (DirectML, the Store build).
    With D: the k rows of D most similar to each row of E (instead of E against itself).
    Returns None when there is no usable GPU (or the `onnx` package is missing)."""
    try:
        from onnx import TensorProto, helper
    except ImportError:
        return None
    prov = pick_providers("auto")[0]
    if prov not in ("CUDAExecutionProvider", "DmlExecutionProvider"):
        return None
    n = len(E)
    kk = min(k + 1, len(D) if D is not None else n)
    k = min(k, kk)
    g = helper.make_graph(
        [helper.make_node("MatMul", ["Q", "Et"], ["S"]),
         helper.make_node("Constant", [], ["K"], value=helper.make_tensor("k", TensorProto.INT64, [1], [kk])),
         helper.make_node("TopK", ["S", "K"], ["V", "I"], axis=-1, largest=1, sorted=1)],
        "knn",
        [helper.make_tensor_value_info("Q", TensorProto.FLOAT, ["m", 512]),
         helper.make_tensor_value_info("Et", TensorProto.FLOAT, [512, "n"])],
        [helper.make_tensor_value_info("V", TensorProto.FLOAT, ["m", kk]),
         helper.make_tensor_value_info("I", TensorProto.INT64, ["m", kk])])
    model = helper.make_model(g, opset_imports=[helper.make_opsetid("", 17)], ir_version=8)
    try:
        so = ort.SessionOptions()
        so.log_severity_level = 3
        if prov == "DmlExecutionProvider":  # DirectML needs these two
            so.enable_mem_pattern = False
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
        else:  # use_tf32=0: full float32 maths, so results match the CPU
            providers = [("CUDAExecutionProvider", {"use_tf32": 0}), "CPUExecutionProvider"]
        sess = ort.InferenceSession(model.SerializeToString(), so, providers=providers)
        if sess.get_providers()[0] != prov:
            return None
        Et = ort.OrtValue.ortvalue_from_numpy(np.ascontiguousarray((E if D is None else D).T),
                                              "dml" if prov == "DmlExecutionProvider" else "cuda", 0)  # stays on the GPU
        idx = np.empty((n, k), np.int64)
        sim = np.empty((n, k), np.float32)
        for s in range(0, n, rows):
            if log:
                log.tick(f"{msg} (GPU): {s / n:.0%}")
            b = sess.io_binding()
            b.bind_cpu_input("Q", np.ascontiguousarray(E[s:s + rows]))
            b.bind_ortvalue_input("Et", Et)
            b.bind_output("V")
            b.bind_output("I")
            sess.run_with_iobinding(b)
            V, I = b.copy_outputs_to_cpu()
            if D is None:
                V[I == np.arange(s, s + len(V))[:, None]] = -3  # drop each face itself
            o = np.argsort(-V, axis=1, kind="stable")[:, :k]
            idx[s:s + rows] = np.take_along_axis(I, o, 1)
            sim[s:s + rows] = np.take_along_axis(V, o, 1)
        return idx, sim
    except Exception as e:  # out of GPU memory, driver trouble...: the CPU still works
        if log:
            log.step(f"GPU search failed ({type(e).__name__}), using the CPU")
        return None


def knn(E, k, log=None, min_sim=None):
    """Each row's k most similar rows. With `min_sim`, neighbours below it are left out
    (sim -2), which is much faster: only the few close matches per face get sorted."""
    n = len(E)
    k = min(k, n - 1)
    if n >= 5000:
        res = _knn_gpu(E, k, log)
        if res is not None:
            idx, sim = res
            if min_sim is not None:
                sim[sim < min_sim] = -2
            return idx, sim
    idx = np.zeros((n, k), np.int64)
    sim = np.full((n, k), -2, np.float32)
    chunk = max(64, min(2048, 20_000_000 // max(n, 1)))  # 4 at once: ~1.3 GB at most, fine on an 8 GB PC

    def work(s):
        S = E[s:s + chunk] @ E.T
        r = np.arange(S.shape[0])
        S[r, s + r] = -2  # not your own neighbour
        if min_sim is None:
            part = np.argpartition(-S, k - 1, axis=1)[:, :k]
            idx[s:s + chunk] = part
            sim[s:s + chunk] = np.take_along_axis(S, part, 1)
            return
        rows, cols = np.nonzero(S >= min_sim)
        v = S[rows, cols]
        o = np.lexsort((-v, rows))  # by row, most similar first
        rows, cols, v = rows[o], cols[o], v[o]
        rank = np.arange(len(rows)) - np.searchsorted(rows, rows, side="left")
        m = rank < k
        idx[s + rows[m], rank[m]] = cols[m]
        sim[s + rows[m], rank[m]] = v[m]

    starts = list(range(0, n, chunk))
    with ThreadPoolExecutor(4) as pool:  # numpy releases the GIL; the matrix maths is multi-threaded too
        for i, _ in enumerate(pool.map(work, starts)):
            if log:
                log.tick(f"Finding each face's closest look-alikes: {(i + 1) / len(starts):.0%}")
    return idx, sim


def chinese_whispers(n, idx, sim, threshold, iters=30, seed=7, log=None, keys=None):
    """keys: a stable id per face (face ids). The visiting order and starting labels come from
    them, so a few added or removed faces don't reshuffle every other group."""
    keys = np.arange(n, dtype=np.int64) if keys is None else np.asarray(keys, np.int64)
    nbrs = [dict() for _ in range(n)]
    ii, jj = np.nonzero(sim >= threshold)
    for i, j in zip(ii.tolist(), jj.tolist()):
        t = int(idx[i, j]); w = float(sim[i, j])
        nbrs[i][t] = w
        nbrs[t][i] = w
    nb = [(list(d.keys()), list(d.values())) for d in nbrs]
    labels = keys.tolist()
    order = np.array([i for i in range(n) if nb[i][0]], np.int64)
    for it in range(iters):
        # a fixed pseudo-random order per face id and round
        h = (keys[order] * 2654435761 + (it + seed) * 40503) % 4294967291
        order = order[np.argsort(h, kind="stable")]
        changed = 0
        for i in order.tolist():
            acc = {}
            for j, w in zip(*nb[i]):
                l = labels[j]
                acc[l] = acc.get(l, 0.0) + w
            best = max(acc, key=acc.get)
            if best != labels[i]:
                labels[i] = best
                changed += 1
        if log:
            log.step(f"Splitting into people, round {it + 1}: {changed:,} faces moved")
        if changed == 0:
            break
    return np.array(labels)


# Chinese whispers only sees each face's closest look-alikes, so someone in thousands of photos ends up in many
# groups (their own near-copies are always closest). Whole groups are easier to compare than single faces: two groups
# are joined when their typical best match (group_similarity) is this much above the usual bar. (`evaluate --tests
# fresh` on a library of 169,000 faces: recall 22% -> 82%, precision 99.7% as before, also for people with few
# photos. A margin of 0.05 joined a little more; this is the stricter one, because groups of strangers can't be checked.)
GROUP_MARGIN = 0.10
GROUP_SHARED = 0.05  # not joined if they're both in more than this share of the smaller group's photos: two people


def join_groups(E, labels, photo, quality, thr, min_faces=3, log=None, per=60, near=15, rounds=20):
    """Join groups of at least min_faces faces that are the same person. In each round every group is joined with at
    most one other, the likeliest first, and the joined groups are compared again. quality: which faces speak for a
    group (the `per` best). Returns the new labels."""
    labels = np.array(labels)
    bar = thr + GROUP_MARGIN
    o = np.lexsort((-quality, labels))
    if not len(o):
        return labels
    mem = {int(labels[c[0]]): c for c in np.split(o, np.flatnonzero(np.diff(labels[o])) + 1) if len(c) >= max(min_faces, 2)}
    photos = {g: set(photo[c].tolist()) for g, c in mem.items()}
    ver, known, before = dict.fromkeys(mem, 0), {}, len(mem)  # known: scores of pairs that didn't change since
    for _ in range(rounds):
        gs = list(mem)
        if len(gs) < 2:
            break
        C = np.stack([E[mem[g][:per]].mean(0) for g in gs])
        C /= np.maximum(np.linalg.norm(C, axis=1, keepdims=True), 1e-9)
        idx, sim = knn(C, near, min_sim=bar - 0.1)  # only look closely at each group's nearest groups
        pairs = {}
        for i, j in zip(*(x.tolist() for x in np.nonzero(sim > -1))):
            a, b = sorted((gs[i], gs[int(idx[i, j])]))
            key = (a, b, ver[a], ver[b])
            if key not in known:
                shared = len(photos[a] & photos[b])
                known[key] = (-1.0 if shared > GROUP_SHARED * min(len(photos[a]), len(photos[b]))
                              else group_similarity(E[mem[a][:per]], E[mem[b][:per]]))
            if known[key] >= bar:
                pairs[(a, b)] = known[key]
        used = set()
        for (a, b), _s in sorted(pairs.items(), key=lambda kv: (-kv[1], kv[0])):
            if a in used or b in used:
                continue
            used.update((a, b))
            if len(mem[a]) < len(mem[b]):
                a, b = b, a
            c = np.concatenate([mem[a], mem.pop(b)])
            mem[a] = c[np.argsort(-quality[c], kind="stable")]
            photos[a] |= photos.pop(b)
            ver[a] += 1
        if not used:
            break
    was = labels.copy()
    for g, c in mem.items():
        labels[c] = g
    # as within a group: a second face from one photo stays only if it clearly looks like the first
    # (the first: the one from the part that gave the group its name, the biggest)
    moved = np.nonzero(labels != was)[0]
    at = {}
    touched = np.unique(labels[moved])
    for i in np.nonzero(np.isin(labels, touched))[0].tolist():
        at.setdefault((int(labels[i]), int(photo[i])), []).append(i)
    alone = 0
    for (g, _p), fs in at.items():
        if len(fs) < 2:
            continue
        fs.sort(key=lambda i: (was[i] != g, -quality[i]))
        kept = [i for i in fs if was[i] == was[fs[0]]]  # these were in one group already
        for i in fs[len(kept):]:
            if float((E[kept] @ E[i]).max()) >= thr + SAME_PHOTO_MARGIN:
                kept.append(i)
            else:
                labels[i] = -1 - i
                alone += 1
    if log and len(mem) < before:
        log.step(f"Joined groups that are the same person: {before:,} -> {len(mem):,}"
                 + (f" ({alone:,} faces left out: that person was already in the photo)" if alone else ""))
    return labels


def groups_of(E, photo, keys, thr, log=None):
    """Chinese whispers on faces: links to each face's 20 closest look-alikes, two faces of one photo only if clearly
    the same person. Returns (labels, idx, sim): what each face was linked to is needed later."""
    idx, sim = knn(E, 20, log, min_sim=thr)  # weaker links are ignored by the grouping anyway
    # two faces in one photo: linked only if clearly the same person (a mirror, a collage)
    sim[(photo[idx] == photo[:, None]) & (sim < thr + SAME_PHOTO_MARGIN)] = -2
    return chinese_whispers(len(E), idx, sim, thr, log=log, keys=keys), idx, sim


def look_alikes(E, photo, keys, quality, person, score, thr, min_faces, log=None):
    """Faces that match a named person one by one (person: who, -1 for nobody; score: how well), but whose own group
    says they're someone else: a brother or sister nobody named yet. A few faces of two relatives often pass the usual
    bar; a whole group of one person's faces passes it by far. So the faces are grouped first, and a group only joins a
    person as a whole: when its typical face matches them GROUP_MARGIN above the bar, as when two groups are joined.
    (`evaluate` on a library with two very alike relatives, with only one of them named: 27% -> 1% of the forgotten people's
    faces joined someone else. The price: groups from years when someone looked different more often wait for your
    answer, 1.8% more of the faces in the year test. A margin of 0.07 gave some of those back, but let three times as many
    wrong faces in.)
    Returns a mask of the faces that shouldn't join (they stay a group, and Same person? asks)."""
    hold = np.zeros(len(E), bool)
    if len(E) < 2:
        return hold
    labels, _, _ = groups_of(E, photo, keys, thr, log)
    labels = join_groups(E, labels, photo, quality, thr, min_faces, None)
    o = np.argsort(labels, kind="stable")
    for m in np.split(o, np.flatnonzero(np.diff(labels[o])) + 1):
        if len(m) < max(min_faces, 2):
            continue
        for p in np.unique(person[m][person[m] >= 0]).tolist():
            typical = np.median(np.where(person[m] == p, score[m], 0))
            if typical < thr + GROUP_MARGIN:
                hold[m[person[m] == p]] = True
    return hold


def _topk(Q, D, k, log=None, msg="Matching faces"):
    """For each row of Q, the k most similar rows of D, best first (GPU if possible)."""
    k = min(k, len(D))
    res = _knn_gpu(Q, k, log, D=D, msg=msg) if len(Q) * len(D) >= 3e7 else None
    if res is not None:
        return res
    top_i = np.empty((len(Q), k), np.int64)
    top_s = np.empty((len(Q), k), np.float32)
    rows = max(64, min(2048, 6_000_000 // max(len(D), 1)))  # ~25 MB of scores at a time, four at once

    def work(s):
        S = Q[s:s + rows] @ D.T
        np.negative(S, out=S)  # (in place: the partition wants the smallest first)
        part = np.argpartition(S, k - 1, axis=1)[:, :k].copy() if k < S.shape[1] else np.tile(np.arange(k), (len(S), 1))
        ps = -np.take_along_axis(S, part, 1)
        o = np.argsort(-ps, axis=1, kind="stable")
        top_i[s:s + rows], top_s[s:s + rows] = np.take_along_axis(part, o, 1), np.take_along_axis(ps, o, 1)
    starts = list(range(0, len(Q), rows))
    if len(starts) == 1:
        work(0)
        return top_i, top_s
    with ThreadPoolExecutor(4) as pool:  # numpy releases the GIL
        for i, _ in enumerate(pool.map(work, starts)):
            if log:
                log.tick(f"{msg}: {(i + 1) / len(starts):.0%}")
    return top_i, top_s


UNSURE_MARGIN = 0.08  # a face in a named person fitting it this much below the join bar is "unsure"
MOVE_MARGIN = 0.05    # a face moves to another named person only if it fits that one this much better
# A person can be in one photo more than once (a mirror, a photo of a photo, a screen). When Whoto sorts
# on its own, a second face of someone in a photo they're already in must look like that other face too
# (and clearly: this margin above the usual bar). Otherwise it's usually someone else, or the back of a head
# that happens to resemble a blurry face of theirs. Faces you put there yourself always stay.
SAME_PHOTO_MARGIN = 0.08
# Faces the detector is unsure of (score below LOW_QUALITY: backs of heads, side views, dark or blurred) look
# alike to the face model whoever they are. On 36,573 confirmed faces they were 5% of the faces and 75% of
# the mix-ups. So they don't recognise other faces, unless a person has nothing clearer. They can still join
# a person themselves, and yours stay where you put them. (A test that forgot 15% of the confirmed faces and
# re-grouped: faces put with the wrong person 13 -> 0; a stricter bar for them to join didn't help further.)
LOW_QUALITY = 0.75


# Children grow up: a face matches the same person's faces from nearby years better than their faces from
# long ago (on confirmed faces: 0.70 for photos close in time, 0.46 years apart). A face that misses the
# usual bar may join a person whose confirmed faces from within NEAR_YEARS match it at NEAR_BAR (2 closest),
# if no other named person comes within NEAR_MARGIN of that. (A test that forgot one whole year of each
# person's confirmed faces: 6 of the 81 faces the usual rule couldn't place were placed, none wrongly. On this
# library it adds about 110 faces; comparing with all trusted faces and a bar of 0.4 added 700, too many
# of them doubtful by eye.)
NEAR_YEARS, NEAR_BAR, NEAR_MARGIN = 2.0, 0.45, 0.1


# Unclear, side-on and small faces match their own person less well, so more of them miss the usual bar. One of them
# may join at HARD_BAR (its 2 closest confirmed faces of the person) if that is clearly more than anyone else reaches:
# the margin keeps out relatives. (On confirmed faces with their whole year hidden, on days not used to choose the
# numbers: right 84 -> 86% of unclear, 94 -> 96% of side-on and 96 -> 97% of small faces; wrong 2.0 -> 2.2% of
# unclear ones, the others as before. In `evaluate --tests year` the gain is about 1% of each kind. A margin of 0.1 placed 1% more, but took in far more faces of people without a name.)
HARD_BAR, HARD_MARGIN = 0.42, 0.15


def _face_years(db, photo):
    """When each face's photo was taken, in years (nan if not known)."""
    t = {}
    for pid, s in db.execute("SELECT id, taken FROM photos WHERE taken IS NOT NULL"):
        try:
            t[pid] = int(s[:4]) + (int(s[5:7]) - 1) / 12 + (int(s[8:10]) - 1) / 365
        except (ValueError, TypeError):
            pass
    return np.array([t.get(p, np.nan) for p in photo.tolist()], np.float64)


def _near_time_match(E, faces, aidx, Lp, years, notp, thr, log=None, chunk=512, near_bar=NEAR_BAR, margin=NEAR_MARGIN,
                     msg="Matching faces to the same person's faces from around the same time"):
    """For `faces` (indexes): the named person whose trusted faces (aidx, person Lp) from around the same time
    match best. Returns (hit mask, person, score) for the hits. (years all the same: from any time.)"""
    bar = thr - (0.5 - near_bar)  # near_bar is for the usual bar of 0.5
    hit = np.zeros(len(faces), bool)
    hp = np.full(len(faces), -1, np.int64)
    hs = np.zeros(len(faces), np.float32)
    if not len(faces) or not len(aidx):
        return hit, hp[hit], hs[hit]
    # Trusted faces sorted by person, then date: a person is one run of columns (so the steps below are whole-
    # matrix operations, np.*.reduceat, not a loop over the people), and within it their faces from around a
    # date are one stretch. Faces are done in date order, so a chunk spans a short time and only the trusted
    # faces within NEAR_YEARS of it need the near-in-time part. A face with no date never matches: skipped.
    TA0 = years[aidx]
    o = np.lexsort((TA0, Lp))  # nan dates last within each person
    aidx, Lp, TA = aidx[o], Lp[o], TA0[o]
    people, starts = np.unique(Lp, return_index=True)
    ends = np.append(starts[1:], len(Lp))
    key = np.searchsorted(people, Lp) * 10000.0 + np.where(np.isnan(TA), 9999.0, TA)  # sorted
    EA_T = np.ascontiguousarray(E[aidx].T)  # once, not per chunk
    apos = {int(a): i for i, a in enumerate(aidx.tolist())}  # a face's own column (it never matches itself)
    ty_all = years[faces]
    todo = np.nonzero(~np.isnan(ty_all))[0]
    todo = todo[np.argsort(ty_all[todo], kind="stable")]
    rank = np.arange(len(people)) * 10000.0
    for c0 in range(0, len(todo), chunk):
        if log:
            log.tick(f"{msg}: {c0:,}/{len(todo):,}")
        rows = todo[c0:c0 + chunk]
        f, ty, n = faces[rows], ty_all[rows], len(rows)
        S = E[f] @ EA_T
        own = [(r, apos[int(x)]) for r, x in enumerate(f.tolist()) if int(x) in apos]
        if own:
            rr, cc = zip(*own)
            S[list(rr), list(cc)] = -2
        best_any = np.maximum.reduceat(S, starts, axis=1)
        # each person's trusted faces dated within NEAR_YEARS of this chunk: one stretch of columns per person
        lo = np.searchsorted(key, rank + (ty[0] - NEAR_YEARS), "left")
        hi = np.searchsorted(key, rank + (ty[-1] + NEAR_YEARS), "right")
        lo, hi = np.clip(lo, starts, ends), np.clip(hi, starts, ends)
        seg = hi - lo
        has = np.nonzero(seg)[0]
        best_near = np.full((n, len(people)), np.float32(-2) - np.float32(0.05), np.float32)  # nothing near
        if len(has):
            cols = np.repeat(lo[has] - np.cumsum(np.r_[0, seg[has][:-1]]), seg[has]) + np.arange(seg[has].sum())
            st = np.r_[0, np.cumsum(seg[has])[:-1]]
            close = np.abs(ty[:, None] - TA[cols][None, :]) <= NEAR_YEARS
            sn = np.where(close, S[:, cols], np.float32(-2))
            # the two best near-in-time scores per person (as np.partition would give them, ties included)
            top1 = np.maximum.reduceat(sn, st, axis=1)
            is1 = sn == np.repeat(top1, seg[has], axis=1)
            n1 = np.add.reduceat(is1, st, axis=1)
            top2 = np.where(n1 >= 2, top1, np.maximum.reduceat(np.where(is1, np.float32(-2), sn), st, axis=1))
            best_near[:, has] = np.where(top2 > -2, (top1 + top2) / 2, top1 - np.float32(0.05))
        rej = notp[f][:, None] == people[None, :]  # never a person the user took this face out of
        best_near[rej] = -2
        j = best_near.argmax(1)
        v = best_near[np.arange(n), j]
        other = best_any.copy()
        other[np.arange(n), j] = -2
        ok = (v >= bar) & (v >= other.max(1) + margin)
        hit[rows], hp[rows], hs[rows] = ok, people[j], v
    return hit, hp[hit], hs[hit]


def side_faces(db, ids):
    """Which of these faces (ids, in order) are side-on."""
    s = np.array([r[0] for r in db.execute(f"SELECT id FROM faces WHERE turn<{SIDE_TURN}")], np.int64)
    return np.isin(ids, s)


def person_fit(E, person, conf, auto, thr, log=None):
    """How well each face fits the person it's in (faces of named/locked people).

    E: embeddings, person: person id of each face, conf: confirmed by the user, auto: added by
    Whoto on its own. Returns (core, fit):
      core: the faces trusted to recognise the person: the confirmed ones plus faces that came
            with the group (when it was named or merged) and agree strongly with the rest of it.
            Faces Whoto added itself are never trusted, so a wrong one can't pull in more.
      fit:  mean similarity to the person's 2 closest core faces (not counting itself).
    Faces of people with 1-2 faces always fit (there's nothing to compare)."""
    n = len(E)
    if not n:
        return np.zeros(0, bool), np.zeros(0, np.float32)
    up, inv, cnt = np.unique(person, return_inverse=True, return_counts=True)
    size = cnt[inv]
    elig = (conf > 0) | (auto == 0)  # may be trusted
    # each face's 16 closest trusted-candidate faces within its own person, so one person's
    # changes don't shift another's
    K = 17
    ti = np.tile(np.arange(n)[:, None], (1, K))  # unused slots point at the face itself (ignored)
    ts = np.full((n, K), -2, np.float32)
    nel = np.zeros(n, np.int64)
    byp = np.argsort(inv, kind="stable")
    for g, mem in enumerate(np.split(byp, np.cumsum(cnt)[:-1])):
        if log:
            log.tick(f"Checking the faces of named people: {g + 1}/{len(up)}")
        el = mem[elig[mem]]
        if not len(el):
            el = mem
        nel[mem] = len(el)
        k = min(K, len(el))
        i_, s_ = _topk(E[mem], E[el], k)
        ti[mem, :k], ts[mem, :k] = el[i_], s_
    selfm = ti == np.arange(n)[:, None]
    same = ~selfm & (ts > -2)
    # support: mean similarity to its 5 closest (trusted-candidate) faces of the same person
    ss = -np.sort(-np.where(same, ts, 0), axis=1)
    m = np.clip(nel - elig, 1, 5)
    support = np.take_along_axis(np.cumsum(ss, axis=1), (m - 1)[:, None], 1)[:, 0] / m
    # Only local agreement counts, not likeness to the person's "average" face: a person can have
    # several looks (as a child and as an adult, after a merge) and each look supports itself.
    # A stray face of someone else has few close look-alikes in the group, so it isn't trusted.
    core = (conf > 0) | (elig & ((size <= 2) | (support >= thr)))
    # every person keeps at least its 3 best-supported faces as core
    ncore = np.bincount(inv, weights=core.astype(float), minlength=len(up))
    for g in np.nonzero(ncore < np.minimum(cnt, 3))[0]:
        mem = np.nonzero(inv == g)[0]
        pool = mem[elig[mem]] if elig[mem].any() else mem
        core[pool[np.argsort(-support[pool])[:3]]] = True
    cs = -np.sort(-np.where(same & core[ti], ts, -2), axis=1)[:, :2]
    if cs.shape[1] < 2:
        cs = np.concatenate([cs, np.full((n, 2 - cs.shape[1]), -2, cs.dtype)], 1)
    fit = np.where(cs[:, 1] > -2, cs.mean(1), np.where(cs[:, 0] > -2, cs[:, 0] - 0.05, -1)).astype(np.float32)
    fit[size <= 2] = 1.0
    return core, fit


_FITS = {}  # person: (what it was worked out from, how well each face fits)


def person_fits(fd, mi, person, conf, auto, thr):
    """person_fit's second result for the faces mi (indexes into face_data, whole people), without working it out again for people
    whose faces and answers are as they were: after one answer only one person is new."""
    out = np.empty(len(mi), np.float32)
    if not len(mi):
        return out
    o = np.argsort(person[mi], kind="stable")
    for part in np.split(o, np.flatnonzero(np.diff(person[mi][o])) + 1):
        mem = mi[part]
        p = int(person[mem[0]])
        key = hashlib.blake2b(repr(thr).encode(), digest_size=16)
        for a in (fd["ids"][mem], conf[mem] > 0, auto[mem] == 0, fd["E"][mem, :2]):  # (:2: numbers of deleted faces are used again)
            key.update(a.tobytes())
        key, hit = key.digest(), _FITS.get(p)
        if not hit or hit[0] != key:
            hit = _FITS[p] = (key, person_fit(fd["E"][mem], person[mem], conf[mem], auto[mem], thr)[1])
        out[part] = hit[1]
    return out


def merge_strays(db, srcs, dst):
    """Before merging groups srcs into person dst: mark the faces of each src that neither agree
    with the rest of that src nor look like dst as added by Whoto (auto=1), so they must
    qualify again at the next re-group instead of being trusted. A coherent group keeps its faces
    even if it looks different from dst (the same person at another age); only its strays drop
    out. Returns how many faces were marked."""
    thr = get_settings(db)["threshold"]
    fd = face_data(db)
    if not len(fd["ids"]):
        return 0
    person, conf, _, auto = face_state(db, fd["ids"], with_auto=True)
    E = fd["E"]
    di = np.nonzero(person == dst)[0]
    D = None
    stray = []
    for src in srcs:
        si = np.nonzero(person == src)[0]
        cand = si[(conf[si] == 0) & (auto[si] == 0)]
        if not len(cand) or src == dst:
            continue
        core_s, _ = person_fit(E[si], person[si], conf[si], auto[si], thr)
        ok = np.isin(cand, si[core_s])
        if len(di) and not ok.all():
            if D is None:  # dst's trusted faces, worked out once
                core_d, _ = person_fit(E[di], person[di], conf[di], auto[di], thr)
                D = E[di[core_d]]
            rest = np.nonzero(~ok)[0]
            if len(D):
                k = min(2, len(D))
                _, s = _topk(E[cand[rest]], D, k)
                ok[rest] = s[:, :k].mean(1) >= thr
        stray += [(int(fd["ids"][i]),) for i in cand[~ok]]
    db.executemany("UPDATE faces SET auto=1 WHERE id=?", stray)
    return len(stray)


def recluster(db, threshold=None, min_faces=None, verbose=False, progress=None):
    """Re-group every face that the user hasn't confirmed.

    1. Named / merged people (locked) keep their identity, but only faces the user
       confirmed are fixed. Each person's trusted core (confirmed faces + faces that came with
       the group and agree strongly with the rest) is used to recognise them.
    2. Every other face is matched against those cores and joins a person it is close to.
       Faces Whoto added on its own must qualify again every time. A face that came with
       a named group only leaves for a better place: another named person it clearly fits
       better, or (step 3) a group that is mostly other people's faces, if it doesn't fit its
       person well. Unsure faces with nowhere better to go stay (Review faces marks them).
    3. What's left is clustered; clusters with >= min_faces become new (unnamed) people.
    """
    device.load(db)
    st = get_settings(db)
    if threshold is not None:
        st["threshold"] = threshold
    if min_faces is not None:
        st["min_faces"] = min_faces
    db.execute("INSERT OR REPLACE INTO meta VALUES('cluster', ?)", (json.dumps(st),))
    t0 = time.time()
    log = _Log(verbose, progress)  # progress(msg): each step, shown on the web page
    if verbose:
        print("Grouping faces ...", flush=True)

    locked = {r["id"] for r in db.execute("SELECT id FROM persons WHERE locked=1")}
    log.step("Loading faces ...")
    fd = face_data(db)
    ids, E, photo = fd["ids"], fd["E"], fd["photo"]
    if not len(ids):
        db.commit()
        return
    old, conf, notp, auto = face_state(db, ids, with_auto=True)
    log.step(f"Loaded {len(ids):,} faces")
    good = (fd["score"] >= st["min_score"]) & (fd["px"] >= st["min_px"])
    thr = st["threshold"]

    in_locked = np.isin(old, list(locked)) if locked else np.zeros(len(ids), bool)
    fixed = in_locked & (conf > 0)          # confirmed by the user: never moves
    was = np.where(in_locked, old, -1)      # the named person a face is in now
    cur = np.where(in_locked & (auto == 0), old, -1)  # ... if it came with the group (added ones re-qualify)
    fit = np.full(len(ids), -1.0, np.float32)
    is_anchor = np.zeros(len(ids), bool)
    mem = np.nonzero(in_locked)[0]
    if len(mem):
        core, f = person_fit(E[mem], old[mem], conf[mem], auto[mem], thr, log)
        is_anchor[mem], fit[mem] = core, f
        log.step(f"{len(locked):,} named people: {int(fixed.sum()):,} confirmed faces, "
                 f"{int(core.sum()):,} trusted faces used to recognise them, {len(mem) - int(core.sum()):,} to check again")
    try:
        if fill_turns(db, log=log):
            db.commit()
    except Exception as e:  # e.g. no models here: side-on faces are then treated like the rest
        log.step(f"Couldn't check faces for side-on views ({e})")
    lowq = fd["score"] < LOW_QUALITY
    if is_anchor.any() and lowq.any():
        clear = np.unique(old[is_anchor & ~lowq])
        weak = is_anchor & lowq & np.isin(old, clear)  # unsure faces of people who have clearer ones
        is_anchor &= ~weak
        log.step(f"{int(weak.sum()):,} unclear faces (back of the head, turned away, blurred) not used to recognise others")
    pers = np.where(is_anchor, old, -1)

    # step 2: match every unconfirmed face against the trusted faces (never a person the user rejected).
    cand = np.where(~fixed)[0]
    proposals = []  # (score, face index, person)
    pcount = {}
    if is_anchor.any() and len(cand):
        aidx = np.nonzero(is_anchor)[0]
        L, Lp = E[aidx], pers[aidx]
        up, uc = np.unique(Lp, return_counts=True)
        pcount = dict(zip(up.tolist(), uc.tolist()))
        apos = np.full(len(ids), -1, np.int64)
        apos[aidx] = np.arange(len(aidx))
        # each face's 9 closest trusted faces: room to drop itself and a person the user rejected
        K = min(9, len(L))
        top_i, top_s = _topk(E[cand], L, K, log, f"Matching {len(cand):,} faces to {len(pcount):,} named people")
        top_p = Lp[top_i]
        top_s = np.where((top_p == notp[cand][:, None]) | (top_i == apos[cand][:, None]), -1, top_s)
        o = np.argsort(-top_s, axis=1, kind="stable")
        top_p, top_s = np.take_along_axis(top_p, o, 1), np.take_along_axis(top_s, o, 1)
        p0, s0 = top_p[:, 0], top_s[:, 0]
        accept = s0 >= thr
        if K >= 2:
            # a face needs to be close to at least 2 faces of the person (or 1 if the person only has 1)
            weak = (top_p[:, 1] != p0) | (top_s[:, 1] < thr - 0.05)
            many = np.array([pcount.get(int(p), 0) > 1 for p in p0.tolist()])
            accept &= ~(weak & many & (s0 < thr + 0.1))
        # growing up: a face that didn't reach the bar may still match the person's faces from around the
        # same time (NEAR_YEARS) at a lower bar, if it is clearly closer to them than to anyone else
        near = np.nonzero(~accept & (cur[cand] < 0) & good[cand])[0]
        na = aidx[conf[aidx] > 0]  # only faces you confirmed: a looser bar needs the surest faces to compare with
        if len(near) and len(na):
            hit, hp, hs = _near_time_match(E, cand[near], na, pers[na], _face_years(db, photo), notp, thr, log)
            accept[near[hit]], p0[near[hit]], s0[near[hit]] = True, hp, hs
            if hit.any():
                log.step(f"{int(hit.sum()):,} more faces matched to the same person's faces from around the same time")
        # unclear, side-on and small faces: a lower bar, but clearly closer to that person than to anyone else
        hard = lowq | (fd["px"] < st["min_px"]) | side_faces(db, ids)
        tough = np.nonzero(~accept & (cur[cand] < 0) & hard[cand] & (top_s[:, 0] >= thr - (0.5 - HARD_BAR)))[0]
        if len(tough) and len(na):
            hit, hp, hs = _near_time_match(E, cand[tough], na, pers[na], np.zeros(len(ids)), notp, thr, log, near_bar=HARD_BAR,
                                           margin=HARD_MARGIN, msg="Matching unclear and side-on faces")
            accept[tough[hit]], p0[tough[hit]], s0[tough[hit]] = True, hp, hs
            if hit.any():
                log.step(f"{int(hit.sum()):,} more unclear, side-on or small faces matched: clearly closer to that person than to anyone else")
        # relatives nobody named yet: held back if their own group says they're someone else
        g = np.nonzero((cur[cand] < 0) & good[cand])[0]
        if accept[g].any():
            quality = fd["score"][cand[g]] * np.minimum(fd["px"][cand[g]], 160) * np.where(lowq[cand[g]], 0.01, 1)
            hold = look_alikes(E[cand[g]], photo[cand[g]], ids[cand[g]], quality, np.where(accept[g], p0[g], -1), s0[g], thr, st["min_faces"], log)
            accept[g[hold]] = False
            if hold.any():
                log.step(f"{int(hold.sum()):,} faces look like a named person but form a group of their own: left for you to name (Same person? asks)")
        c_cur, c_fit = cur[cand], fit[cand]
        moves = accept & (c_cur >= 0) & (p0 != c_cur) & (s0 >= c_fit + MOVE_MARGIN)
        keep_here = (c_cur >= 0) & ~moves & (c_fit >= thr - UNSURE_MARGIN)
        unsure = (c_cur >= 0) & ~moves & ~keep_here  # decided after step 3
        join = ((c_cur < 0) & accept) | moves
        proposals = (list(zip(c_fit[keep_here].tolist(), cand[keep_here].tolist(), c_cur[keep_here].tolist()))
                     + list(zip(s0[join].tolist(), cand[join].tolist(), p0[join].tolist())))
        unsure_faces = cand[unsure]
    else:
        unsure_faces = np.zeros(0, np.int64)
    # A person can be in a photo more than once. Faces you put in a person (confirmed, or that came with
    # the group when you named or merged it) always stay. Faces Whoto adds on its own: a second one
    # in a photo that person is already in must match clearly (SAME_PHOTO_MARGIN), not just a look-alike.
    taken = {}  # (photo, person) -> the faces of that person in that photo
    for fi in np.nonzero(fixed)[0].tolist():
        taken.setdefault((int(photo[fi]), int(old[fi])), []).append(fi)
    assigned, same_photo = {}, 0
    for sc, fi, p in sorted(proposals, reverse=True):
        if cur[fi] == p:  # stays where it is: no check
            taken.setdefault((int(photo[fi]), p), []).append(fi)
            assigned[fi] = p
    for sc, fi, p in sorted(proposals, reverse=True):
        if cur[fi] == p:
            continue
        key = (int(photo[fi]), p)
        if key in taken and float((E[taken[key]] @ E[fi]).max()) < thr + SAME_PHOTO_MARGIN:
            same_photo += 1  # that person is already in this photo and this face doesn't look like them there
            continue
        taken.setdefault(key, []).append(fi)
        assigned[fi] = p
    if locked:
        log.step(f"{len(unsure_faces):,} faces fit their named person poorly: they move only if they "
                 "turn out to belong to another group"
                 + (f"; {same_photo:,} look-alikes not added: that person is already in the photo" if same_photo else ""))

    # step 3: cluster the rest (with the unsure faces of named people, to see where they belong)
    unsure_set = set(unsure_faces.tolist())
    rest = np.array([i for i in cand if i not in assigned and (good[i] or i in unsure_set)], dtype=int)
    go_home = set(unsure_set)  # unsure faces stay with their person unless they find a group below
    new_clusters = []
    if len(rest) >= 2:
        log.step(f"Grouping the other {len(rest):,} clear faces "
                 f"({len(cand) - len(assigned) - len(rest):,} small/blurry ones are left ungrouped)")
        pr = photo[rest]
        labels, idx, sim = groups_of(E[rest], pr, ids[rest], thr, log)
        # a group can still collect two faces from one photo through others: a second face stays only
        # if it clearly looks like the group's other face in that photo (a mirror, a photo of a photo)
        strong = (sim >= thr) & (labels[idx] == labels[:, None])
        gfit = np.where(strong, sim, 0).sum(1)
        twin = np.where(strong & (pr[idx] == pr[:, None]), sim, -2).max(1)  # links to same-photo faces are all clear ones
        o = np.lexsort((-gfit, pr, labels))
        dup = np.zeros(len(rest), bool)
        dup[o[1:]] = (labels[o[1:]] == labels[o[:-1]]) & (pr[o[1:]] == pr[o[:-1]]) & (twin[o[1:]] < thr)
        if dup.any():
            labels = np.where(dup, -1 - np.arange(len(rest)), labels)  # each removed face alone
            log.step(f"{int(dup.sum()):,} look-alikes left out of a group that already had that person in the same photo")
        # someone in many photos comes out as several groups: join those
        quality = fd["score"][rest] * np.minimum(fd["px"][rest], 160) * np.where(lowq[rest], 0.01, 1)  # unclear faces last
        labels = join_groups(E[rest], labels, pr, quality, thr, st["min_faces"], log)
        # an unsure face of a named person moves to the group it landed in only if that group is
        # mostly other people's faces (at least min_faces of them); otherwise it goes back home
        home = np.where(np.isin(rest, unsure_faces), cur[rest], -1)
        if len(unsure_faces):
            lab_home = {}
            for lab, h in zip(labels.tolist(), home.tolist()):
                if h >= 0:
                    lab_home[(lab, h)] = lab_home.get((lab, h), 0) + 1
            usz = dict(zip(*[a.tolist() for a in np.unique(labels, return_counts=True)]))
            back = np.zeros(len(rest), bool)
            for r in np.nonzero(home >= 0)[0].tolist():
                lab, h = int(labels[r]), int(home[r])
                others = usz[lab] - lab_home[(lab, h)]
                if others >= st["min_faces"] and others > lab_home[(lab, h)]:
                    go_home.discard(int(rest[r]))
                else:
                    back[r] = True
            labels = np.where(back, -1 - np.arange(len(rest)), labels)
        uniq, counts = np.unique(labels, return_counts=True)
        for lab, cnt in zip(uniq, counts):
            if cnt >= st["min_faces"]:
                new_clusters.append(rest[labels == lab])
        log.step(f"{len(new_clusters):,} groups with at least {st['min_faces']} faces")

    # write results. Each face row also holds its thumbnail, so rewriting a row is costly:
    # keep the ids of unnamed groups that came back mostly the same, and only write the
    # faces whose group really changed (usually a small fraction).
    for fi in go_home:  # back home (it came with the group, so it may share a photo with another face there)
        assigned[fi] = int(cur[fi])
    new = np.where(fixed, old, -1)
    new_auto = np.zeros(len(ids), np.int64)
    for fi, p in assigned.items():
        new[fi] = p
        new_auto[fi] = 0 if cur[fi] == p else 1  # added by Whoto (not with the group, not confirmed)
    unlocked_old = {r["id"] for r in db.execute("SELECT id FROM persons WHERE locked=0")}
    new_clusters.sort(key=len, reverse=True)
    pairs = []  # (faces in common, cluster index, old group id)
    for ci, members in enumerate(new_clusters):
        vals, cnts = np.unique(old[members], return_counts=True)
        pairs += [(int(c), ci, int(v)) for v, c in zip(vals, cnts) if int(v) in unlocked_old]
    keep, used = {}, set()
    for cnt, ci, pid in sorted(pairs, reverse=True):
        if ci not in keep and pid not in used:
            keep[ci] = pid
            used.add(pid)

    log.step("Saving groups to the database ...")
    db.set_progress_handler(lambda: log.tick("Saving groups to the database ...", every=2) or 0, 100_000)
    try:
        for ci, members in enumerate(new_clusters):
            pid = keep.get(ci) or db.execute("INSERT INTO persons(name, locked) VALUES(NULL, 0)").lastrowid
            new[members] = pid
        moved_out, moved_in = {}, {}
        for fi in np.nonzero((was >= 0) & (new != was))[0].tolist():
            moved_out[int(was[fi])] = moved_out.get(int(was[fi]), 0) + 1
        for fi in np.nonzero(np.isin(new, list(locked)) & (new != was))[0].tolist():
            moved_in[int(new[fi])] = moved_in.get(int(new[fi]), 0) + 1
        if locked:
            log.step(f"Named people: {sum(moved_in.values()):,} faces joined, {sum(moved_out.values()):,} left "
                     "(fit someone else better, or no longer close enough)")
        new_auto[fixed] = 0
        changed = np.nonzero((new != old) | (new_auto != auto))[0]
        log.step(f"{len(changed):,} of {len(ids):,} faces changed group; writing only those")
        db.executemany("UPDATE faces SET person_id=?, auto=? WHERE id=?",
                       [(int(new[i]) if new[i] >= 0 else None, int(new_auto[i]), int(ids[i])) for i in changed])
        # shown on each person's page until the next re-group
        db.execute("INSERT OR REPLACE INTO meta VALUES('last_regroup', ?)",
                   (json.dumps({"time": time.strftime("%Y-%m-%d %H:%M"),
                                "out": {str(k): v for k, v in moved_out.items()},
                                "in": {str(k): v for k, v in moved_in.items()}}),))
        gone = [(p,) for p in unlocked_old - used]
        person_gone(db, [p for p, in gone])
        db.executemany("DELETE FROM persons WHERE id=?", gone)
        db.execute("DELETE FROM undo")  # faces moved: earlier actions can't be undone cleanly any more
        log.step("Writing changes to disk ...")
        db.commit()
    finally:
        db.set_progress_handler(None, 0)
    log.step("Saved")
    if verbose:
        print(f"Grouped {len(ids):,} faces in {time.time() - t0:.0f}s: "
              f"{len(new_clusters)} unnamed groups, {sum(1 for p in assigned.values() if p in locked):,} faces "
              f"in {len(locked)} named people.")
        log.step("Looking for 'Same person?' questions ...")
        nq = len(find_suggestions(db))
        if nq:
            print(f"{nq} 'Same person?' question{'s' if nq != 1 else ''} waiting: run 'serve' and open the Same person? tab.")


def person_samples(fd, person, conf, pids, per=60, ids=None):
    """The clearest `per` faces of each person in `pids` (confirmed ones first), as
    {person_id: normalised embeddings}. ids: a dict to fill with {person_id: their face ids}."""
    want = np.isin(person, list(pids))
    sel = np.nonzero(want)[0]
    quality = fd["score"][sel] * np.minimum(fd["px"][sel], 160)
    o = np.lexsort((-quality, -conf[sel], person[sel]))  # by person, confirmed first, clearest first
    sel, ps = sel[o], person[sel[o]]
    starts = np.searchsorted(ps, ps, side="left")
    sel, ps = sel[np.arange(len(sel)) - starts < per], ps[np.arange(len(ps)) - starts < per]
    out = {}
    bounds = np.flatnonzero(np.diff(ps)) + 1
    for chunk in np.split(np.arange(len(sel)), bounds):
        if len(chunk):
            out[int(ps[chunk[0]])] = fd["E"][sel[chunk]]
            if ids is not None:
                ids[int(ps[chunk[0]])] = fd["ids"][sel[chunk]]
    return out


def group_similarity(A, B):
    """How alike two groups of faces are: for each face, its best match in the other group;
    the median of those, averaged both ways. Robust to a few odd faces in either group."""
    S = A @ B.T
    return 0.5 * (float(np.median(S.max(1))) + float(np.median(S.max(0))))


_SIM_CACHE = {}  # (sample faces of a, sample faces of b) -> group_similarity: most groups don't change between answers


class _Groups:
    """What the Same person? questions need about every group: names, sizes, sample
    faces, photos, and an average face per group. state: face_state(db, ids) if already read."""

    def __init__(self, db, state=None):
        self.thr = get_settings(db)["threshold"]
        self.info = {r["id"]: r for r in db.execute(
            "SELECT p.id, p.name, COUNT(f.id) n FROM persons p JOIN faces f ON f.person_id=p.id "
            "GROUP BY p.id")}
        self.pids = []
        if len(self.info) < 2:
            return
        fd = face_data(db)
        person, conf = (state or face_state(db, fd["ids"]))[:2]
        sids = {}
        self.samples = person_samples(fd, person, conf, self.info, ids=sids)
        self.sig = {p: hash(v.tobytes()) for p, v in sids.items()}
        self.pids = [p for p in self.info if p in self.samples]
        if len(self.pids) < 2:
            self.pids = []
            return
        self.photos = {}
        m = np.nonzero(np.isin(person, self.pids))[0]
        o = m[np.argsort(person[m], kind="stable")]
        ps, phs = person[o], fd["photo"][o]
        bounds = np.flatnonzero(np.diff(ps)) + 1
        for a, b in zip(np.r_[0, bounds].tolist(), np.r_[bounds, len(ps)].tolist()):
            if b > a:
                self.photos[int(ps[a])] = set(phs[a:b].tolist())
        C = np.stack([self.samples[p].mean(0) for p in self.pids])
        self.C = C / np.linalg.norm(C, axis=1, keepdims=True)
        self.pos = {p: i for i, p in enumerate(self.pids)}
        self.rejected = {(r["a"], r["b"]) for r in db.execute("SELECT a, b FROM not_same")}

    def score(self, a, b, cs):
        """How likely a and b are one person, or None if they shouldn't be asked about."""
        info = self.info
        key = (min(a, b), max(a, b))
        named = bool(info[a]["name"]) + bool(info[b]["name"])
        if a == b or cs < 0.25 or key in self.rejected or named == 2:
            return None
        shared = len(self.photos[a] & self.photos[b])
        if shared >= 3 and shared >= 0.2 * min(len(self.photos[a]), len(self.photos[b])):
            return None  # often seen side by side: two different people (once or twice can be a mirror or collage)
        ck = (self.sig[a], self.sig[b]) if a < b else (self.sig[b], self.sig[a])
        s = _SIM_CACHE.get(ck)
        if s is None:
            if len(_SIM_CACHE) > 500_000:
                _SIM_CACHE.clear()
            s = _SIM_CACHE[ck] = group_similarity(self.samples[a], self.samples[b])
        return s if s >= self.thr - (0.15 if named else 0.10) else None  # two unnamed: only fairly likely

    def candidates(self, target, limit=40):
        """Unnamed groups that may be the same person as `target`, likeliest first: [(pid, score)]."""
        if target not in self.pos:
            return []
        cs = self.C @ self.C[self.pos[target]]
        out = []
        for j in np.argsort(-cs)[:limit * 3].tolist():
            b = self.pids[j]
            if b == target or self.info[b]["name"]:
                continue
            s = self.score(target, b, float(cs[j]))
            if s is not None:
                out.append((b, s))
        out.sort(key=lambda t: -t[1])
        return out[:limit]


def find_suggestions(db, groups=None):
    """Pairs of groups that might be one person. Each group appears once.

    Never pairs two named people, a pair the user already said are
    different, or two groups that appear together in photos (then they're two people).
    Order: questions about named people first, then the likeliest, then the ones that
    would move the most faces. Returns [(a, b, score)]; b is the named one if any."""
    g = groups or _Groups(db)
    if not g.pids:
        return []
    thr, info, pids = g.thr, g.info, g.pids
    idx, csim = knn(g.C, 8)  # only look closely at each group's 8 nearest groups
    scored = {}
    for i, a in enumerate(pids):
        for j, cs in zip(idx[i].tolist(), csim[i].tolist()):
            b = pids[j]
            key = (min(a, b), max(a, b))
            if key in scored:
                continue
            s = g.score(a, b, cs)
            if s is not None:
                scored[key] = s
    pairs, used = [], set()
    for (a, b), s in sorted(scored.items(), key=lambda kv: -kv[1]):  # each group: its best match
        if a in used or b in used:
            continue
        used.update((a, b))
        # b is the "target": the named group, else the bigger one
        if info[a]["name"] or (not info[b]["name"] and info[a]["n"] > info[b]["n"]):
            a, b = b, a
        pairs.append((a, b, s))
    pairs.sort(key=lambda t: (not info[t[1]]["name"], t[2] < thr, -info[t[0]]["n"], -t[2]))
    return pairs


def maybe_faces(db, pid, limit=60, margin=0.12):
    """Faces that look a bit like person `pid` but weren't close enough to join on their own,
    closest first: [(face id, photo id)]. Skips faces confirmed as someone else and faces the
    user said aren't this person. (A face in a photo this person is already in can still be them:
    a mirror, a collage.)"""
    st = get_settings(db)
    thr = st["threshold"]
    fd = face_data(db)
    ids, E, photo = fd["ids"], fd["E"], fd["photo"]
    person, conf, notp, auto = face_state(db, ids, with_auto=True)
    mine = person == pid
    mi = np.nonzero(mine)[0]
    if not len(mi):
        return []
    core, _ = person_fit(E[mi], person[mi], conf[mi], auto[mi], thr)
    anchors = mi[core]
    quality = fd["score"] * np.minimum(fd["px"], 160)
    anchors = anchors[np.argsort(-quality[anchors])[:300]]
    locked = [r[0] for r in db.execute("SELECT id FROM persons WHERE locked=1")]
    confirmed_elsewhere = np.isin(person, locked) & (conf > 0) & ~mine
    good = (fd["score"] >= st["min_score"]) & (fd["px"] >= st["min_px"])
    cand = np.nonzero(good & ~mine & ~confirmed_elsewhere & (notp != pid))[0]
    A = E[anchors]
    k = min(2, len(anchors))
    scores = np.empty(len(cand), np.float32)
    for s in range(0, len(cand), 8192):
        S = E[cand[s:s + 8192]] @ A.T
        scores[s:s + 8192] = (-np.partition(-S, k - 1, axis=1)[:, :k]).mean(1)  # mean of its 2 best matches
    keep = scores >= thr - margin
    cand, scores = cand[keep], scores[keep]
    o = np.argsort(-scores)[:limit]
    return [(int(ids[i]), int(photo[i])) for i in cand[o]]


def cmd_cluster(args):
    db = open_db(args.db)
    recluster(db, args.threshold, args.min_faces, verbose=True)


def cmd_reset(args):
    db = open_db(args.db)
    n = db.execute("SELECT COUNT(*) FROM persons WHERE name IS NOT NULL").fetchone()[0]
    if not args.yes:
        print(f"This removes every group, all {n} names, every confirmed face and all your answers "
              "(photos and faces are kept). Run again with --yes to do it.")
        return
    print("Backing up the library ...", flush=True)
    bak = make_backup(args.db, "reset")
    db.execute("UPDATE faces SET person_id=NULL, pinned=0, auto=0, not_person=NULL "
               "WHERE person_id IS NOT NULL OR pinned OR auto OR not_person IS NOT NULL")
    db.execute("DELETE FROM not_same")
    person_gone(db, [r[0] for r in db.execute("SELECT id FROM persons")])
    db.execute("DELETE FROM persons")
    db.execute("DELETE FROM meta WHERE k='last_regroup'")
    db.commit()
    print(f"Removed all groups and {n} names. To undo: python -m whoto backup --restore \"{bak.name}\" --yes")
    if not args.no_cluster:
        recluster(db, verbose=True)
