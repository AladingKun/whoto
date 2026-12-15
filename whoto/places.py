"""Places: where photos were taken (from the GPS the camera or phone saved in the photo)."""

import json
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image


def map_offline(db):
    """Settings: draw the map on this computer only (no map pictures from OpenStreetMap)."""
    r = db.execute("SELECT v FROM meta WHERE k='map'").fetchone()
    return bool(r and r[0] == "offline")


PLACES_URL = "https://download.geonames.org/export/dump/"  # free list of the world's towns (GeoNames, CC BY 4.0)
PLACES_FILES = ("cities15000.zip", "admin1CodesASCII.txt", "countryInfo.txt")
PLACE_NEAR_KM = 25  # further than this from the closest town: "Near <town>"
# the map's code (Leaflet) and an outline of the world's countries (Natural Earth, public domain), kept in
# places/lib so the map works without internet (then without the OpenStreetMap pictures: a plainer map)
MAP_LIB = {"leaflet.js": "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js",
           "leaflet.css": "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css",
           "leaflet.markercluster.js": "https://unpkg.com/leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js",
           "MarkerCluster.css": "https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.css"}
WORLD_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_50m_admin_0_countries.geojson"


def _fetch(url, dest):
    tmp = Path(str(dest) + ".part")
    urllib.request.urlretrieve(url, tmp)
    tmp.replace(dest)


def ensure_map_files(data_dir):
    """Downloads the map's files once (about 1.5 MB). Raises if that's not possible (no internet)."""
    d = Path(data_dir) / "lib"
    d.mkdir(parents=True, exist_ok=True)
    for f, u in MAP_LIB.items():
        if not (d / f).exists():
            _fetch(u, d / f)
    w = d / "world.json"
    if not w.exists():
        with urllib.request.urlopen(WORLD_URL, timeout=120) as r:
            raw = json.loads(r.read())
        rnd = lambda c: [round(c[0], 3), round(c[1], 3)] if c and isinstance(c[0], (int, float)) else [rnd(x) for x in c]
        feats = [{"type": "Feature", "geometry": {"type": f["geometry"]["type"], "coordinates": rnd(f["geometry"]["coordinates"])},
                  "properties": {"n": f["properties"].get("NAME_EN") or f["properties"].get("NAME"),
                                 "x": f["properties"].get("LABEL_X"), "y": f["properties"].get("LABEL_Y"),
                                 "r": f["properties"].get("LABELRANK") or 9}}
                 for f in raw["features"] if f.get("geometry")]
        tmp = Path(str(w) + ".part")
        tmp.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":")), encoding="utf-8")
        tmp.replace(w)


def _gps_deg(v):
    if isinstance(v, (int, float)):
        return float(v)
    v = [float(x) for x in v] + [0.0, 0.0]
    return v[0] + v[1] / 60 + v[2] / 3600


def read_gps(path):
    """(lat, lon) where the photo was taken; None if it has no location (or isn't a photo PIL can read).
    Raises OSError if the file can't be opened at all (missing, drive not connected): try again later."""
    import math
    try:
        im = Image.open(path)
    except Exception as e:
        if isinstance(e, OSError) and e.errno is not None:  # missing, no access, drive gone
            raise
        return None  # a broken photo, or not one PIL knows
    try:
        with im:
            g = im.getexif().get_ifd(0x8825)
        if not g or 2 not in g or 4 not in g:
            return None
        lat, lon = _gps_deg(g[2]), _gps_deg(g[4])
        ref = lambda k: (g.get(k).decode("ascii", "ignore") if isinstance(g.get(k), bytes) else str(g.get(k) or "")).strip().upper()
        if ref(1).startswith("S"):
            lat = -lat
        if ref(3).startswith("W"):
            lon = -lon
    except Exception:
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)) or abs(lat) > 90 or abs(lon) > 180 or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None  # 0,0 is what some cameras write when they had no GPS fix
    return round(lat, 6), round(lon, 6)


def photo_exif(path):
    """Camera details saved in the photo, as [(label, text)], and its real size in pixels (or None)."""
    out, size = [], None
    try:
        with Image.open(path) as im:
            size = im.size
            ex = im.getexif()
            sub = ex.get_ifd(0x8769)
    except Exception:
        return out, size
    if ex.get(274) in (5, 6, 7, 8) and size:  # turned on its side
        size = (size[1], size[0])
    num = lambda v: float(v) if v is not None else None

    def txt(v):
        return (v.decode("utf-8", "ignore") if isinstance(v, bytes) else str(v or "")).strip(" \x00")
    make, model = txt(ex.get(271)), txt(ex.get(272))
    cam = model if model.lower().startswith(make.lower().split()[0] if make else "") else f"{make} {model}".strip()
    if cam:
        out.append(("Camera", cam))
    if txt(sub.get(0xA434)):
        out.append(("Lens", txt(sub.get(0xA434))))
    try:
        bits = []
        f = num(sub.get(33437))
        if f:
            bits.append(f"f/{f:g}")
        t = num(sub.get(33434))
        if t:
            bits.append(f"1/{round(1 / t)} s" if t < 0.5 else f"{t:g} s")
        iso = sub.get(34855)
        if isinstance(iso, (tuple, list)):
            iso = iso[0] if iso else None
        if iso:
            bits.append(f"ISO {iso}")
        fl, fl35 = num(sub.get(37386)), sub.get(41989)
        if fl:
            bits.append(f"{fl:g} mm" + (f" ({fl35} mm equiv.)" if fl35 and abs(fl35 - fl) > 0.5 else ""))
        if bits:
            out.append(("Exposure", " · ".join(bits)))
    except Exception:
        pass
    sw = txt(ex.get(305))
    if sw and len(sw) < 40:
        out.append(("Software", sw))
    return out, size


def nice_date(taken):
    """'2018-09-02 16:56:04' -> 'Sunday 2 September 2018, 4:56 pm'."""
    import datetime
    try:
        t = datetime.datetime.strptime(taken[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return taken or "No date"
    return f"{t:%A} {t.day} {t:%B %Y}, {t.hour % 12 or 12}:{t:%M} {'am' if t.hour < 12 else 'pm'}"


def _unit(lat, lon):
    la, lo = np.radians(np.asarray(lat, np.float64)), np.radians(np.asarray(lon, np.float64))
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], 1).astype(np.float32)


_GAZ = {}


def gazetteer(data_dir):
    """Every town of 15,000+ people: where it is and 'Town, Region, Country'. Downloaded once (about 3 MB)."""
    if "v" in _GAZ:
        return _GAZ["v"]
    d = Path(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    for f in PLACES_FILES:
        if not (d / f).exists():
            tmp = d / (f + ".part")
            urllib.request.urlretrieve(PLACES_URL + f, tmp)
            tmp.replace(d / f)
    countries, admin1 = {}, {}
    for line in open(d / "countryInfo.txt", encoding="utf-8"):
        if not line.startswith("#"):
            c = line.rstrip("\n").split("\t")
            if len(c) > 4:
                countries[c[0]] = c[4]
    for line in open(d / "admin1CodesASCII.txt", encoding="utf-8"):
        c = line.rstrip("\n").split("\t")
        if len(c) > 1:
            admin1[c[0]] = c[1]
    with zipfile.ZipFile(d / "cities15000.zip") as z:
        text = z.read("cities15000.txt").decode("utf-8")
    names, lat, lon, short, pop = [], [], [], [], []
    for line in text.splitlines():
        c = line.split("\t")
        if len(c) < 11:
            continue
        name, cc = c[1], c[8]
        region = admin1.get(f"{cc}.{c[10]}", "")
        parts = [name]
        if region and region not in name and name not in region:
            parts.append(region)
        country = countries.get(cc, cc)
        if country and country != name:
            parts.append(country)
        names.append(", ".join(parts))
        lat.append(float(c[4]))
        lon.append(float(c[5]))
        short.append(name)
        pop.append(int(c[14]) if len(c) > 14 and c[14].isdigit() else 0)
    _GAZ["v"] = {"names": names, "U": _unit(lat, lon), "short": short, "lat": np.array(lat, np.float32),
                 "lon": np.array(lon, np.float32), "pop": np.array(pop, np.int64)}
    return _GAZ["v"]


def place_names(points, data_dir):
    """The closest town to each (lat, lon), worked out on this computer."""
    gz = gazetteer(data_dir)
    if not len(points):
        return []
    P = np.asarray(points, np.float64)
    U, out = _unit(P[:, 0], P[:, 1]), []
    for i in range(0, len(U), 512):
        s = U[i:i + 512] @ gz["U"].T
        j = s.argmax(1)
        km = np.degrees(np.arccos(np.clip(s[np.arange(len(j)), j], -1, 1))) * 111.2
        out += [("Near " if k > PLACE_NEAR_KM else "") + gz["names"][x] for x, k in zip(j, km)]
    return out


def read_locations(db, data_dir, progress=None, stop=None, workers=16):
    """Reads the location of every photo not read yet, then names the places. Returns (read, with a location)."""
    progress = progress or (lambda *a: None)
    rows = db.execute("SELECT p.id, p.path FROM photos p LEFT JOIN photo_gps g ON g.photo_id=p.id "
                      "WHERE g.photo_id IS NULL ORDER BY p.id").fetchall()

    def one(r):
        try:
            return read_gps(r[1]) or (None, None)
        except OSError:
            return False  # can't open it now: leave it for next time
    found = 0
    with ThreadPoolExecutor(workers) as pool:
        for i in range(0, len(rows), 400):
            if stop and stop():
                return i, found
            progress(f"Reading where photos were taken: {i:,} of {len(rows):,} …", i, len(rows))
            chunk = rows[i:i + 400]
            res = list(pool.map(one, chunk))
            add = [(r[0], *g, r[0]) for r, g in zip(chunk, res) if g is not False]
            found += sum(1 for a in add if a[1] is not None)
            db.executemany("INSERT OR REPLACE INTO photo_gps(photo_id, lat, lon) SELECT ?, ?, ? "
                           "WHERE EXISTS(SELECT 1 FROM photos WHERE id=?)", add)  # it may have gone meanwhile
            db.commit()
    todo = db.execute("SELECT photo_id, lat, lon FROM photo_gps WHERE lat IS NOT NULL AND place IS NULL").fetchall()
    if todo:
        progress(f"Naming the places of {len(todo):,} photos …", 0, 0)
        names = place_names([(r[1], r[2]) for r in todo], data_dir)
        db.executemany("UPDATE photo_gps SET place=? WHERE photo_id=?", [(n, r[0]) for n, r in zip(names, todo)])
        db.commit()
    return len(rows), found
