"""Places: where photos were taken (from the GPS the camera or phone saved in the photo)."""

import json
import re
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


def town_words(data_dir):
    """For each town of the gazetteer, every way its name is written, in small letters: "name, region, country,other,other"."""
    if "w" not in _GAZ:
        names = gazetteer(data_dir)["names"]
        with zipfile.ZipFile(Path(data_dir) / "cities15000.zip") as z:
            rows = [c for c in (x.split("\t") for x in z.read("cities15000.txt").decode("utf-8").splitlines()) if len(c) >= 11]
        _GAZ["w"] = [f"{n},{c[2]},{c[3]}".lower() for n, c in zip(names, rows)]
    return _GAZ["w"]


# Regions and countries in Chinese (GeoNames' list of towns only has other names for the towns)
_REGIONS_ZH = {
    "Xinjiang": "新疆", "Yunnan": "云南 雲南", "Heilongjiang": "黑龙江 黑龍江", "Jilin": "吉林", "Liaoning": "辽宁 遼寧", "Inner Mongolia": "内蒙古 內蒙古",
    "Hebei": "河北", "Shanxi": "山西", "Shaanxi": "陕西 陝西", "Gansu": "甘肃 甘肅", "Qinghai": "青海", "Ningxia": "宁夏 寧夏", "Tibet": "西藏", "Sichuan": "四川",
    "Guizhou": "贵州 貴州", "Guangxi": "广西 廣西", "Guangdong": "广东 廣東", "Hainan": "海南", "Hunan": "湖南", "Hubei": "湖北", "Henan": "河南", "Shandong": "山东 山東",
    "Jiangsu": "江苏 江蘇", "Zhejiang": "浙江", "Anhui": "安徽", "Fujian": "福建", "Jiangxi": "江西", "China": "中国 中國", "Hong Kong": "香港", "Macao": "澳门 澳門",
    "Taiwan": "台湾 台灣 臺灣", "Japan": "日本", "South Korea": "韩国 韓國", "Thailand": "泰国 泰國", "Singapore": "新加坡", "Malaysia": "马来西亚 馬來西亞",
    "Vietnam": "越南", "Indonesia": "印度尼西亚 印尼", "India": "印度", "Australia": "澳大利亚 澳洲 澳大利亞", "New Zealand": "新西兰 紐西蘭", "United States": "美国 美國",
    "Canada": "加拿大", "Mexico": "墨西哥", "Brazil": "巴西", "United Kingdom": "英国 英國", "France": "法国 法國", "Germany": "德国 德國", "Italy": "意大利 義大利",
    "Spain": "西班牙", "Portugal": "葡萄牙", "Switzerland": "瑞士", "Austria": "奥地利 奧地利", "Netherlands": "荷兰 荷蘭", "Belgium": "比利时 比利時", "Greece": "希腊 希臘",
    "Turkey": "土耳其", "Russia": "俄罗斯 俄羅斯", "Egypt": "埃及", "United Arab Emirates": "阿联酋 阿聯酋"}
_ALSO = {"United States": ["usa", "united states of america", "america"], "United Kingdom": ["great britain", "britain", "england"]}


def other_place_names(names, data_dir):
    """{place: how else it's written}, for these place names: "Beijing" is also 北京 and Pékin. From the list of towns
    (nothing is downloaded: without it there are only the regions above)."""
    out = {n: _REGIONS_ZH.get(n, "").split() + _ALSO.get(n, []) for n in names}
    z = Path(data_dir) / "cities15000.zip"
    if not z.exists():
        return out
    best = {}
    with zipfile.ZipFile(z) as f, f.open("cities15000.txt") as lines:
        for raw in lines:
            c = raw.decode("utf-8").split("\t")
            if len(c) > 14 and c[1] in out:  # towns with the same name: the biggest
                n = int(c[14] or 0)
                if n >= best.get(c[1], (-1,))[0]:
                    best[c[1]] = (n, c[3])
    for name, (_, others) in best.items():
        out[name] += others.split(",")
    return out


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


def is_date(t):
    """Is it a date as photos have it ("2019-07-04 …")? Some cameras write zeros."""
    return bool(t and re.match(r"(1[89]|20)\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", t))


def has_own_date(path):
    """Does the photo itself say when it was taken? OSError if the file can't be opened now."""
    try:
        im = Image.open(path)
    except Exception as e:
        if isinstance(e, OSError) and e.errno is not None:
            raise
        return False
    try:
        with im:
            x = im.getexif()
            return is_date(str(x.get_ifd(0x8769).get(36867) or x.get(306) or "").strip().replace(":", "-", 2))
    except Exception:
        return False


OWN_TODO = "own_date IS NULL AND missing_since IS NULL AND error IS NULL"


def read_own_dates(db, progress=None, stop=None, workers=16):
    """For photos scanned before this was kept (photos.own_date): was the date in the photo, or is it only the file's? A date
    that isn't the file's (in any time zone) must have been in the photo; the others are opened."""
    from datetime import datetime, timezone
    progress = progress or (lambda *a: None)
    rows = db.execute("SELECT p.id, p.path, p.mtime, IFNULL(e.orig_taken, p.taken) t FROM photos p LEFT JOIN photo_edits e ON e.photo_id=p.id "
                      f"WHERE {OWN_TODO} ORDER BY p.id").fetchall()
    look, sure = [], []
    for r in rows:
        try:
            s = (datetime.fromtimestamp(r["mtime"], timezone.utc).replace(tzinfo=None) - datetime.strptime(r["t"][:19], "%Y-%m-%d %H:%M:%S")).total_seconds()
            alike = abs(s) < 15 * 3600 and abs(s - round(s / 900) * 900) < 2
        except (ValueError, TypeError, OverflowError, OSError):
            alike = True
        (look if alike else sure).append(r)
    db.executemany("UPDATE photos SET own_date=1 WHERE id=?", [(r["id"],) for r in sure])
    db.commit()

    def one(r):
        try:
            return int(has_own_date(r["path"]))
        except OSError:
            return None  # can't open it now: next time
    with ThreadPoolExecutor(workers) as pool:
        for i in range(0, len(look), 400):
            if stop and stop():
                return
            progress(f"Checking which photos say when they were taken: {i:,} of {len(look):,} …", i, len(look))
            chunk = look[i:i + 400]
            db.executemany("UPDATE photos SET own_date=? WHERE id=?", [(v, r["id"]) for r, v in zip(chunk, pool.map(one, chunk)) if v is not None])
            db.commit()


def read_locations(db, data_dir, progress=None, stop=None, workers=16):
    """Reads the location of every photo not read yet, then names the places. Returns (read, with a location)."""
    progress = progress or (lambda *a: None)
    rows = db.execute("SELECT p.id, p.path FROM photos p LEFT JOIN photo_gps g ON g.photo_id=p.id "
                      "WHERE g.photo_id IS NULL AND p.missing_since IS NULL ORDER BY p.id").fetchall()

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
