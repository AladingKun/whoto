"""Safety: only this computer's own Whoto pages can use Whoto, backups can be put back, export folder names are
safe, and bulk hiding can be undone."""
import json
import sqlite3
import time

import pytest

import whoto
from conftest import BASE, client_for, get, post


# ---- only Whoto's own pages ------------------------------------------------------------------------------

def test_pages_answer_on_this_computer(library):
    c = client_for(library[0])
    assert get(c, "/").status_code == 200
    assert c.get("/", base_url="http://localhost:8765").status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8765", "127.0.0.1.evil.example", "192.168.1.5:8765"])
def test_other_host_names_are_refused(library, host):
    """DNS rebinding: another site's name pointed at 127.0.0.1 must not read photos or names."""
    c = client_for(library[0])
    assert c.get("/", base_url=f"http://{host}").status_code == 403
    assert c.get("/api/people", base_url=f"http://{host}").status_code == 403


@pytest.mark.parametrize("origin", ["https://evil.example", "http://127.0.0.1:3000", "null", "http://localhost.evil.example:8765"])
def test_changes_from_other_pages_are_refused(library, origin):
    c = client_for(library[0])
    r = c.post("/api/autoscan/seen", data="{}", content_type="text/plain", headers={"Origin": origin}, base_url=BASE)
    assert r.status_code == 403


def test_cross_site_without_origin_is_refused(library):
    c = client_for(library[0])
    r = c.post("/api/autoscan/seen", json={}, headers={"Sec-Fetch-Site": "cross-site"}, base_url=BASE)
    assert r.status_code == 403


def test_changes_from_own_pages_and_scripts_work(library):
    c = client_for(library[0])
    assert post(c, "/api/autoscan/seen").status_code == 200
    assert post(c, "/api/autoscan/seen", Origin="http://localhost:8765").status_code == 200
    assert c.post("/api/autoscan/seen", json={}, base_url=BASE).status_code == 200  # no Origin: a script, like curl


# ---- backups --------------------------------------------------------------------------------------------

def names(db_path):
    con = sqlite3.connect(str(db_path))
    try:
        return dict(con.execute("SELECT id, name FROM persons"))
    finally:
        con.close()


def test_put_back_happens_at_the_next_start(library):
    db_path, _ = library
    pid = next(iter(names(db_path)))
    whoto.make_backup(db_path, "hand")
    con = sqlite3.connect(str(db_path))
    con.execute("UPDATE persons SET name='Changed later' WHERE id=?", (pid,))
    con.commit()
    con.close()
    c = client_for(db_path)
    name = whoto.list_backups(db_path)[0]["path"].name
    r = post(c, "/api/backup/putback", {"name": name}).get_json()
    assert r.get("ok") and whoto.pending_restore_file(db_path).exists()
    assert names(db_path)[pid] == "Changed later", "nothing happens while Whoto runs"
    whoto.put_back_pending(db_path)  # what the next start does
    assert names(db_path)[pid] is None, "back to the backup"
    assert not whoto.pending_restore_file(db_path).exists()
    assert any(b["why"] == "restore" for b in whoto.list_backups(db_path)), "the library from before was saved"


def test_put_back_can_be_cancelled_and_refuses_unknown_backups(library):
    db_path, _ = library
    whoto.make_backup(db_path, "hand")
    c = client_for(db_path)
    assert "error" in post(c, "/api/backup/putback", {"name": "../../library.db"}).get_json()
    post(c, "/api/backup/putback", {"name": whoto.list_backups(db_path)[0]["path"].name})
    assert post(c, "/api/backup/putback", {"cancel": 1}).get_json().get("ok")
    assert not whoto.pending_restore_file(db_path).exists()


def test_safety_copy_from_put_back_is_never_pruned(library):
    db_path, _ = library
    whoto.make_backup(db_path, "restore")
    for _ in range(whoto.BACKUPS_KEEP + 2):
        time.sleep(1.05)  # backups are named by the second
        whoto.make_backup(db_path, "daily")
    whys = [b["why"] for b in whoto.list_backups(db_path)]
    assert "restore" in whys
    assert whys.count("daily") == whoto.BACKUPS_KEEP


# ---- export folder names --------------------------------------------------------------------------------

@pytest.mark.parametrize("name, folder", [
    ("李四", "李四"), ("..", "unnamed"), (".", "unnamed"), ("...", "unnamed"), ("", "unnamed"),
    ("Con", "Con_"), ("aux", "aux_"), ("Com1", "Com1_"), ("con.txt", "con.txt_"), ("Conan", "Conan"),
    ("Bob.", "Bob"), ("  Amy  ", "Amy"), ("A/B\\C:D", "A_B_C_D"), ("Mary Jane (Mum)", "Mary Jane (Mum)")])
def test_export_folder_names(name, folder):
    assert whoto._safe(name) == folder


# ---- bulk hiding ------------------------------------------------------------------------------------------

def test_hide_many_then_undo(library):
    db_path, _ = library
    c = client_for(db_path)
    ids = list(names(db_path))
    r = post(c, "/api/persons/hide", {"ids": ids}).get_json()
    assert r.get("ok") and r["label"] == f"Hid {len(ids)} groups"
    con = sqlite3.connect(str(db_path))
    assert con.execute("SELECT COUNT(*) FROM persons WHERE hidden=1").fetchone()[0] == len(ids)
    con.close()
    assert post(c, "/api/undo").get_json().get("ok")
    con = sqlite3.connect(str(db_path))
    assert con.execute("SELECT COUNT(*) FROM persons WHERE hidden=1").fetchone()[0] == 0
    con.close()


@pytest.mark.parametrize("how", ["merge", "dissolve"])
def test_undo_brings_back_the_star_and_picture(library, how):
    db_path, faces = library
    c = client_for(db_path)
    a, b = list(names(db_path))[:2]
    post(c, f"/api/person/{a}/rename", {"name": "Anna"})
    post(c, f"/api/person/{b}/rename", {"name": "Ben"})
    q = "SELECT name, fav, cover FROM persons WHERE id=?"
    con = sqlite3.connect(str(db_path))
    face = con.execute("SELECT MAX(id) FROM faces WHERE person_id=?", (a,)).fetchone()[0]
    assert post(c, f"/api/person/{a}/fav", {"fav": 1}).get_json().get("ok")
    assert post(c, f"/api/person/{a}/cover", {"face": face}).get_json().get("ok")
    assert post(c, f"/api/person/{a}/{how}", {"name": "Ben"}).get_json().get("ok")
    assert con.execute(q, (a,)).fetchone() is None
    assert post(c, "/api/undo").get_json().get("ok")
    assert con.execute(q, (a,)).fetchone() == ("Anna", 1, face)
    con.close()


def test_undo_steps_saved_by_older_versions_still_work(library):
    """They have no picture or star for a person."""
    db_path, _ = library
    c = client_for(db_path)
    a = next(iter(names(db_path)))
    post(c, f"/api/person/{a}/dissolve")
    con = sqlite3.connect(str(db_path))
    uid, data = con.execute("SELECT id, data FROM undo ORDER BY id DESC LIMIT 1").fetchone()
    s = json.loads(data)
    s["persons"] = [p[:4] for p in s["persons"]]
    con.execute("UPDATE undo SET data=? WHERE id=?", (json.dumps(s), uid))
    con.commit()
    con.close()
    assert post(c, "/api/undo").get_json().get("ok")
    assert a in names(db_path)


def test_regroup_runs_in_the_background_and_never_twice(library):
    c = client_for(library[0])
    assert post(c, "/api/recluster").get_json().get("ok")
    second = post(c, "/api/recluster").get_json()
    status = get(c, "/api/folders/status").get_json()
    assert "error" in second or status["state"] == "done", "refused while the first one runs"
    for _ in range(100):
        status = get(c, "/api/folders/status").get_json()
        if status["state"] != "running":
            break
        time.sleep(0.1)
    assert status["state"] == "done", status


def test_big_panoramas_are_read():
    from PIL import Image
    assert Image.MAX_IMAGE_PIXELS >= 200_000_000
