"""The review pages in a real browser: what each key and button does, how often the server is asked, and what's on one screen.
Skipped where Playwright (pip install playwright) or a browser for it is missing."""
import json
import threading

import pytest

import whoto
from conftest import make_library

play = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def chrome():
    with play.sync_playwright() as p:
        for how in ({}, {"channel": "chrome"}):
            try:
                b = p.chromium.launch(args=["--no-sandbox"], **how)
                break
            except play.Error:
                b = None
        if not b:
            pytest.skip("no browser for Playwright")
        yield b
        b.close()


class Site:
    """Whoto with made-up people, on a free port of this computer, and a page in the browser."""

    def __init__(self, chrome, tmp, monkeypatch, groups=3, people=1, names=None, size=(1280, 720), theme="light"):
        from werkzeug.serving import make_server
        self.path = make_library(tmp, people=people + groups * people, faces_each=6)[0]
        d = whoto.open_db(self.path)
        ids = [r[0] for r in d.execute("SELECT id FROM persons ORDER BY id")]
        self.who = ids[:people]
        self.groups = {p: ids[people + k * groups:people + (k + 1) * groups] for k, p in enumerate(self.who)}
        for k, p in enumerate(self.who):
            d.execute("UPDATE persons SET name=?, locked=1 WHERE id=?", ((names or [f"Anna{chr(97 + i)}" for i in range(26)])[k], p))
        d.commit()
        d.close()

        def left(gr, t):
            q = whoto.open_db(self.path)
            apart = {tuple(r) for r in q.execute("SELECT a, b FROM not_same")}
            q.close()
            return [g for g in self.groups.get(t, []) if g in gr.pids and (min(g, t), max(g, t)) not in apart]
        # the first two groups of everyone are very likely
        monkeypatch.setattr("whoto.web.review.find_suggestions", lambda d, g: [(left(g, t)[0], t, .9) for t in self.who if t in g.pids and left(g, t)])
        monkeypatch.setattr("whoto.grouping._Groups.candidates", lambda s, t, limit=40: [(g, .95 if g in self.groups[t][:2] else .1) for g in left(s, t)])
        app = whoto.create_app(self.path, tmp / "models")
        self.srv = make_server("127.0.0.1", 0, app, threaded=True)
        self.url = f"http://127.0.0.1:{self.srv.port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.ctx = chrome.new_context(viewport={"width": size[0], "height": size[1]}, reduced_motion="reduce")
        self.ctx.add_cookies([{"name": "theme", "value": theme, "url": self.url}])
        self.pg = self.ctx.new_page()
        self.pg.set_default_timeout(6000)
        self.errors, self.posts = [], []
        self.pg.on("pageerror", lambda e: self.errors.append(str(e)))
        self.pg.on("request", lambda r: self.posts.append((r.url[len(self.url):], r.post_data_json)) if r.method == "POST" else None)

    def open(self, u):
        self.pg.goto(self.url + u)
        self.pg.wait_for_timeout(250)
        return self.pg

    def rows(self, q):
        d = whoto.open_db(self.path)
        try:
            return [tuple(r) for r in d.execute(q)]
        finally:
            d.close()

    def all(self):
        return [self.rows(q) for q in ("SELECT id, person_id FROM faces ORDER BY id", "SELECT id, name FROM persons ORDER BY id", "SELECT a, b FROM not_same ORDER BY a, b")]

    def choices(self):
        return self.pg.evaluate("[...document.querySelectorAll('.scd')].map(c=>c.dataset.is)")

    def sent(self, u):
        return [b for p, b in self.posts if p == u]

    def close(self):
        self.ctx.close()
        self.srv.shutdown()


@pytest.fixture
def site(chrome, tmp_path, monkeypatch):
    made = []

    def make(**kw):
        made.append(Site(chrome, tmp_path / str(len(made)), monkeypatch, **kw))
        return made[-1]
    yield make
    for s in made:
        s.close()
        assert s.errors == []


@pytest.mark.parametrize("how", ["key", "menu"])
def test_marking_the_likely_ones_leaves_your_own_choices(site, how):
    s = site()
    pg, (a, b, c) = s.open("/suggest"), s.groups[s.who[0]]
    was = s.all()
    pg.keyboard.press("n")
    for _ in range(2):
        if how == "key":
            pg.keyboard.press("l")
        else:
            pg.evaluate("svAll('likely')")
    assert s.choices() == ["diff", "same", ""] and s.posts == []
    pg.evaluate("svApply()")
    pg.wait_for_timeout(700)
    assert s.sent("/api/suggest/batch") == [{"target": s.who[0], "yes": [b], "no": [a]}]
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(700)
    assert s.all() == was and s.choices() == ["diff", "same", ""]
    pg.evaluate("svAll('rest')")
    assert s.choices() == ["diff", "same", "diff"]
    pg.evaluate("svAll('clear')")
    assert s.choices() == ["", "", ""] and pg.locator("[data-all=clear]").is_disabled()


def faces(pg, n):
    """/api/check answered here: n faces, no real server needed."""
    asked, on = [], {"fail": False}

    def answer(route):
        b = route.request.post_data_json
        asked.append(b)
        if on["fail"]:
            return route.fulfill(status=500, body="oops")
        left = [i for i in range(1, n + 1) if i not in b["skip"]]
        it = [{"fid": i, "photo": 1, "box": [.3, .3, .6, .7], "pid": 1, "name": "Anna", "refs": [2], "me": [i, 1, "", .3, .3, .6, .7], "look": [[2, 1, "", .3, .3, .6, .7]]} for i in left[:b["n"]]]
        route.fulfill(json={"items": it, "total": len(left) - len(it)})
    pg.route("**/api/check", answer)
    return asked, on


@pytest.mark.parametrize("n, want", [(0, 1), (1, 1), (9, 1), (10, 1), (30, 1), (31, 2)])
def test_faces_are_asked_for_once(site, n, want):
    s = site(groups=1)
    asked, _ = faces(s.pg, n)
    pg = s.open("/check?mode=one")
    pg.wait_for_timeout(400)
    for _ in range(n):
        pg.keyboard.press("s")
        pg.keyboard.press("ArrowRight")  # (the key it was before)
    pg.wait_for_timeout(500)
    assert len(asked) == want and "All checked" in pg.inner_text("#ck")
    assert (f"{n} face" in pg.inner_text("#ck")) == bool(n)
    if n:  # and once more when you ask for them again
        pg.click("text=Show skipped faces again")
        pg.wait_for_timeout(400)
        assert len(asked) == want + 1 and pg.locator(".ckcard").count() == 1


def test_a_failure_is_said_and_asked_again_only_by_you(site):
    s = site(groups=1)
    asked, on = faces(s.pg, 3)
    on["fail"] = True
    pg = s.open("/check?mode=one")
    pg.wait_for_timeout(600)
    assert len(asked) == 1 and "Try again" in pg.inner_text("#ck") and "All checked" not in pg.inner_text("#ck")
    on["fail"] = False
    pg.click("#ck >> text=Try again")
    pg.wait_for_timeout(300)
    assert "3 left" in pg.inner_text("#ck") and len(asked) == 2


def test_an_answer_that_was_not_saved_comes_back(site):
    s = site(groups=1)
    faces(s.pg, 1)
    s.pg.route("**/api/faces/confirm", lambda r: (s.pg.wait_for_timeout(300), r.fulfill(json={"error": "No."})))
    pg = s.open("/check?mode=one")
    pg.keyboard.press("y")
    assert "All checked" not in pg.inner_text("#ck")
    pg.wait_for_timeout(700)
    assert "1 left" in pg.inner_text("#ck")


@pytest.mark.parametrize("page, button", [("/todo", ".tupd button"), ("/suggest", ".svtop .menu button:last-child"), ("/suggest?view=pairs", "main .bar button >> nth=0")])
def test_update_groups_is_asked_first(site, page, button):
    s = site()
    d = whoto.open_db(s.path)
    d.execute("INSERT INTO undo(time, label, data) VALUES('2026-01-01 10:00', 'Named: Anna', '{}')")
    d.commit()
    d.close()
    s.pg.route("**/api/recluster", lambda r: r.fulfill(json={"error": "Not now."}))
    pg = s.open(page)
    if page == "/suggest":
        pg.keyboard.press("y")
    for how in ("Escape", "cancel", "yes"):
        if page == "/suggest":
            pg.click(".svtop details summary")
        pg.click(button)
        assert "Update face groups?" in pg.inner_text(".pmodal") and s.sent("/api/recluster") == []
        if how == "yes":
            pg.click(".pmodal .dyes")
        elif how == "Escape":
            pg.keyboard.press("Escape")
        else:
            pg.click(".pmodal >> text=Cancel")
        pg.wait_for_timeout(150)
        assert pg.locator(".pmodal").count() == 0
    assert len(s.sent("/api/recluster")) == 1
    if page == "/suggest":
        assert s.choices()[0] == "same"


def test_one_apply_for_one_person(site):
    """Everything pressed while the first answer is on its way is ignored: nothing is sent twice or lands on the next person."""
    s = site(people=3, groups=2)
    s.pg.route("**/api/suggest/batch", lambda r: (s.pg.wait_for_timeout(300), r.continue_()))
    pg = s.open("/suggest")
    pg.keyboard.press("y")
    pg.evaluate("svApply();svApply();svSkip();svAll('likely');svSet(svCards()[1].dataset.gid,'diff')")
    pg.wait_for_timeout(1300)
    assert len(s.sent("/api/suggest/batch")) == 1 and pg.inner_text(".svpos") == "Person 2 of 3" and s.choices() == ["", ""]


def test_back_after_a_skip_changes_nothing(site):
    s = site(people=3, groups=2)
    pg = s.open("/suggest")
    pg.keyboard.press("y")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(600)
    now = s.all()
    pg.keyboard.press("n")
    pg.keyboard.press("s")
    pg.wait_for_timeout(600)
    assert pg.inner_text("#svback") == "Return to skipped person"
    pg.click("#svback")
    pg.wait_for_timeout(600)
    assert s.all() == now and s.sent("/api/undo") == [] and pg.inner_text(".svpos") == "Person 2 of 3" and s.choices() == ["diff", ""]
    assert pg.inner_text("#svback") == "Undo last answer"


def test_undo_never_takes_back_something_else(site):
    s = site(people=2, groups=2)
    pg = s.open("/suggest")
    pg.keyboard.press("y")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(600)
    other = s.ctx.new_page()  # the same library in another tab
    other.goto(s.url + "/todo")
    other.evaluate("""fetch('/api/person/%d/rename',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:'Berta'})})""" % s.who[1])
    other.wait_for_timeout(400)
    now = s.all()
    assert "Berta" in json.dumps(now)
    pg.keyboard.press("Control+z")
    pg.wait_for_timeout(700)
    assert s.all() == now and "nothing was undone" in pg.inner_text("#toast")
    assert pg.locator("#svback").is_disabled() and "Berta" in (pg.get_attribute("#undo", "data-step") or "")
    pg.keyboard.press("Control+z")  # now it says what it takes back
    pg.wait_for_timeout(700)
    assert "Berta" not in json.dumps(s.all()) and pg.locator("#svback").is_enabled()


def test_a_group_that_changed_has_to_be_looked_at_again(site):
    s = site(groups=3)
    pg, (a, b, c) = s.open("/suggest"), s.groups[s.who[0]]
    pg.keyboard.press("y")
    pg.keyboard.press("n")
    d = whoto.open_db(s.path)  # a face of b joins a
    d.execute("UPDATE faces SET person_id=? WHERE id=(SELECT MIN(id) FROM faces WHERE person_id=?)", (a, b))
    whoto.db.bump_faces_version(d)
    d.commit()
    d.close()
    s.open("/suggest")
    assert s.choices() == ["", "", ""] and "2 choices were cleared" in pg.inner_text("#toast")


@pytest.mark.parametrize("groups", [1, 2, 3, 6, 12])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_person_fits_on_one_screen(site, groups, theme):
    """1280 × 720: the first group's photos, its buttons and Apply, without scrolling. And never wider than the window."""
    s = site(groups=groups, theme=theme, names=["Maximiliane Alexandra Konstantinopel-Oberhuber"])
    pg = s.open("/suggest")
    look = lambda q: pg.evaluate("q=>[...document.querySelectorAll(q)].map(e=>{const r=e.getBoundingClientRect();return [r.left,r.top,r.right,r.bottom]})", q)
    bar = look(".svbar")[0]
    first = pg.evaluate("(()=>{const c=document.querySelector('.scd');return [...c.querySelectorAll('.svf img,.svd button')].map(e=>{const r=e.getBoundingClientRect();return [r.width,r.height,r.bottom]})})()")
    assert bar[3] <= 720 and all(w > 40 and h > 20 and y <= bar[1] for w, h, y in first), (bar, first)
    assert len(first) == 4 + (2 if groups == 1 else 3)
    for w in (1280, 1024, 390):
        pg.set_viewport_size({"width": w, "height": 720})
        assert pg.evaluate("document.documentElement.scrollWidth") <= w
        assert pg.evaluate("[...document.querySelectorAll('.svd button,.svbar button')].every(b=>b.scrollWidth<=b.clientWidth+1)"), w


def test_a_note_after_ten_people(site):
    s = site(people=2, groups=2)
    pg = s.open("/suggest")
    pg.evaluate("SV.hist=[...Array(9)].map((x,i)=>({id:900+i,yes:1,no:0,later:0,step:null,was:{}}));svSave()")
    pg.keyboard.press("y")
    pg.keyboard.press("Enter")
    pg.wait_for_timeout(700)
    assert "10 people reviewed · 10 groups merged · Finish for now" in pg.inner_text("#toast") and pg.locator(".scd").count() == 2
    s.open("/suggest")
    assert "reviewed" not in pg.inner_text("#toast")


def test_nothing_is_asked_while_you_look(site):
    s = site()
    seen = []
    s.pg.on("request", lambda r: seen.append(r.url))
    for u in ("/todo", "/suggest", "/check?mode=one"):
        s.open(u)
        s.pg.wait_for_timeout(900)
        seen.clear()
        s.pg.wait_for_timeout(1200)
        assert seen == [], u


def test_review_says_when_it_could_not_count(site):
    s = site()
    s.pg.route("**/api/todo/counts", lambda r: r.fulfill(status=500, body="oops"))
    pg = s.open("/todo")
    assert "Try again" in pg.inner_text("#t-q") and "✓" not in pg.inner_text(".tnext")
    pg.unroute("**/api/todo/counts")
    pg.click("#t-q .tretry")
    pg.wait_for_selector("#t-q .tnum[data-n]")
    assert pg.inner_text("#t-q .tnum") == "3 groups" or "group" in pg.inner_text("#t-q .tnum")
    assert pg.locator(".tsec:visible h2").count() >= 1 and "0 " not in pg.inner_text(".tsec >> nth=0")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_no_page_is_wider_than_its_window(site, theme):
    s = site(theme=theme)
    for w in (1280, 900, 390):
        s.pg.set_viewport_size({"width": w, "height": 720})
        for u in ("/", "/photos", "/photos?as=calendar", "/todo", "/settings", "/folders", "/cleanup", "/strangers", f"/p/{s.who[0]}", f"/p/{s.who[0]}?tab=faces"):
            s.open(u)
            assert s.pg.evaluate("document.documentElement.scrollWidth") <= w, (u, w)


def test_the_narrow_menu_is_kept(site):
    s = site()
    pg, wide = s.open("/todo"), "document.querySelector('.side').offsetWidth"
    assert pg.evaluate(wide) > 200
    pg.click(".navm")
    s.open("/photos")
    assert pg.evaluate(wide) == 64 and pg.locator(".side nav a").first.is_visible()


def test_the_rare_tools_of_the_viewer(site):
    s = site()
    pg = s.open("/photos")
    pg.locator("[data-view]").first.click()
    pg.click(".vmore summary")
    assert pg.locator("#vdel").is_visible() and pg.locator("#vreveal").is_visible()
    pg.click(".vmore >> text=Add face")
    assert pg.locator(".drawlayer").count() == 1 and pg.locator(".vmore[open]").count() == 0
