"""Family: impossible relations are refused when added, older ones are listed under Problems, real-life
exceptions are allowed, and the sentences come in the page's language."""
import whoto
from conftest import client_for, get, post


def add(client, pid, other, role, **headers):
    return post(client, "/api/relations", {"pid": pid, "other": other, "role": role}, **headers).get_json()


def relations(db_path):
    db = whoto.open_db(db_path)
    try:
        return {tuple(r) for r in db.execute("SELECT a, b, base FROM relations")}
    finally:
        db.close()


def test_ordinary_relations_are_added(family_library):
    db_path, p = family_library
    c = client_for(db_path)
    assert add(c, p["B"], p["A"], "parent").get("ok")  # A is B's parent
    assert add(c, p["B"], p["C"], "sibling").get("ok")
    assert (p["A"], p["B"], "parent") in relations(db_path)


def test_loop_is_refused(family_library):
    db_path, p = family_library
    c = client_for(db_path)
    assert add(c, p["B"], p["A"], "parent").get("ok")  # A is B's parent
    before = relations(db_path)
    r = add(c, p["A"], p["B"], "parent")  # B as A's parent: a circle
    assert "error" in r and "own ancestor" in r["error"]
    assert relations(db_path) == before, "nothing saved"


def test_loop_through_a_grandparent_is_refused(family_library):
    db_path, p = family_library
    c = client_for(db_path)
    assert add(c, p["B"], p["A"], "parent").get("ok")  # A > B
    assert add(c, p["C"], p["B"], "parent").get("ok")  # B > C
    r = add(c, p["A"], p["C"], "parent")  # C > A
    assert "error" in r and "own ancestor" in r["error"]


def test_third_parent_is_refused(family_library):
    db_path, p = family_library
    c = client_for(db_path)
    assert add(c, p["C"], p["A"], "parent").get("ok")
    assert add(c, p["C"], p["B"], "parent").get("ok")
    r = add(c, p["C"], p["D"], "parent")
    assert "error" in r and "3 parents" in r["error"]


def test_two_kinds_of_family_is_refused_with_the_direct_reason(family_library):
    db_path, p = family_library
    c = client_for(db_path)
    assert add(c, p["B"], p["A"], "parent").get("ok")
    r = add(c, p["B"], p["A"], "sibling")
    assert "error" in r and "one kind of family" in r["error"]


def test_spouse_who_is_an_ancestor_is_refused(family_library):
    db_path, p = family_library
    c = client_for(db_path)
    assert add(c, p["B"], p["A"], "parent").get("ok")  # A > B
    assert add(c, p["C"], p["B"], "parent").get("ok")  # B > C
    r = add(c, p["C"], p["A"], "spouse")  # A is C's grandparent
    assert "error" in r


def test_marrying_a_cousin_is_allowed(family_library):
    db_path, p = family_library
    c = client_for(db_path)
    assert add(c, p["A"], p["B"], "cousin").get("ok")
    assert add(c, p["A"], p["B"], "spouse").get("ok")


def test_rel_problems_lists_older_mistakes_once(family_library):
    db_path, p = family_library
    db = whoto.open_db(db_path)  # set before the checks existed: straight into the database
    for parent in "ABC":
        db.execute("INSERT INTO relations VALUES(?,?,?)", (p[parent], p["D"], "parent"))
    db.execute("INSERT INTO relations VALUES(?,?,?)", (p["D"], p["E"], "sibling"))  # E gets the 3 parents too
    db.commit()
    probs = whoto.rel_problems(db)
    db.close()
    assert [x["kind"] for x in probs] == ["parents"], "D and E share the same 3 parents: one problem"
    assert set(probs[0]["people"][:probs[0]["kids"]]) == {p["D"], p["E"]}


def test_problems_page_and_remove(family_library):
    db_path, p = family_library
    db = whoto.open_db(db_path)
    db.execute("INSERT INTO relations VALUES(?,?,?)", (min(p["A"], p["B"]), max(p["A"], p["B"]), "sibling"))
    db.execute("INSERT INTO relations VALUES(?,?,?)", (p["A"], p["B"], "parent"))
    db.commit()
    db.close()
    c = client_for(db_path)
    html = get(c, "/peoplemap?view=problems").get_data(as_text=True)
    assert "Set as two kinds of family" in html and '<b class="rn">Person A</b>' in html
    assert "don’t add up" in get(c, "/peoplemap").get_data(as_text=True)
    r = post(c, "/api/relations/delete", {"a": min(p["A"], p["B"]), "b": max(p["A"], p["B"]), "base": "sibling"}).get_json()
    assert r.get("ok")
    assert "Nothing to fix" in get(c, "/peoplemap?view=problems").get_data(as_text=True)


def test_sentences_in_chinese(family_library):
    db_path, p = family_library
    c = client_for(db_path)
    assert add(c, p["B"], p["A"], "parent").get("ok")
    c.set_cookie("lang", "zh", domain="127.0.0.1")  # Chinese, as Settings sets it
    r = add(c, p["A"], p["B"], "parent")
    assert r["error"].startswith("无法添加：") and "祖先" in r["error"]


def test_sentences_in_another_language(family_library):
    db_path, p = family_library
    c = client_for(db_path)
    assert add(c, p["C"], p["A"], "parent").get("ok")
    assert add(c, p["C"], p["B"], "parent").get("ok")
    c.set_cookie("lang", "es", domain="127.0.0.1")
    r = add(c, p["C"], p["D"], "parent")
    assert r["error"].startswith("No se puede añadir: ") and "3 padres" in r["error"] and "Person D" in r["error"]


def test_sentences_in_traditional_chinese(family_library):
    db_path, p = family_library
    c = client_for(db_path)
    assert add(c, p["B"], p["A"], "parent").get("ok")
    c.set_cookie("lang", "zh-TW", domain="127.0.0.1")
    r = add(c, p["B"], p["A"], "sibling")
    assert r["error"].startswith("無法新增：") and "，而且" in r["error"] and "一種親屬關係" in r["error"], r["error"]
