"""Understanding a search like "Anna and Ben in Beijing in 2019": the people you named, places, dates, and what's left
(what the photo shows: see look.py). Plain rules, no model: a name, place or date is found by looking for it in the text."""

import re
import unicodedata
from datetime import date


# Words that only hold a sentence together, dropped from the ends of what's left over (the 9 languages of the pages).
FILLER = set("""photo photos picture pictures pic pics image images shot shots of with and or in at on the a an from to by for near me my show find
all any some every during taken when where who was were is are together 's s &
foto fotos imagen imágenes de del con y e en el la los las un una unos unas por para juntos
photo photos image images du des avec et à au aux dans le les une sur par pour ensemble d l
foto fotos bild bilder von vom mit und im am auf der die das den dem ein eine einen zusammen
foto fotos imagem imagens do da dos das com em no na nos nas o os as um uma juntos""".split())
FILLER_CJK = sorted(["的照片", "的相片", "的合影", "的合照", "照片", "相片", "合影", "合照", "图片", "圖片", "一起", "拍的", "拍摄的", "拍攝的", "所有", "找", "我们", "的", "和", "跟", "与", "與", "在", "是",
                     "写真", "の", "と", "で", "に", "を", "が", "は", "一緒", "사진", "함께", "에서", "와", "과", "의", "이랑", "랑", "하고", "에", "찍은"], key=len, reverse=True)
ONLY = r"\b(?:only|just|alone|by themselves)\b|只有|单独|單獨"
CJK = "\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af"


class Query:
    """What a search asks for. people: ids, all in the photo; only: and nobody else; places: each a set of place names that
    mean it; start, end: dates as text ('2019', '2019-03', '2019-03-09'), both included; months: these months of any year;
    text: what's left; found: [(kind, label, value)], for the page to show what was understood; south: seasons as they are
    south of the equator; replaced: the parts of found that a filter chosen by hand took the place of."""

    def __init__(self):
        self.people, self.places, self.months, self.found = [], [], set(), []
        self.start = self.end = None
        self.only, self.text, self.south, self.replaced = False, "", False, set()

    def __bool__(self):
        return bool(self.people or self.places or self.months or self.start or self.end or self.text)


def _norm(s):
    return " ".join(unicodedata.normalize("NFKC", s).split())


def _pattern(word):
    """A name in a text: a whole word in Latin letters (also right after Chinese, Japanese or Korean: 北京でAnna), anywhere
    in Chinese, Japanese or Korean (no spaces there)."""
    letter = rf"[^\W\d_{CJK}]"
    w = re.escape(word)
    return (f"(?<!{letter})" if not re.match(f"[{CJK}]", word) else "") + w + (f"(?!{letter})" if not re.search(f"[{CJK}]$", word) else "")


class _Text:
    """The search text, with the parts already understood blanked out by \\0."""

    def __init__(self, s):
        self.s = s

    def take(self, pattern):
        m = re.search(pattern, self.s, re.I)
        if m:
            self.s = self.s[:m.start()] + "\0" + self.s[m.end():]
        return m

    def rest(self):
        out = []
        for part in self.s.split("\0"):
            out.append(_trim(part))
        return " ".join(p for p in out if p)


def _trim(s):
    """Without filler words and punctuation at both ends (words inside stay: "a dog on the beach")."""
    while True:
        was = s = s.strip(" \t,.;:!?'\"“”‘’、，。；：！？·-–—()（）")
        first, last = re.match(r"\S+", s), re.search(r"\S+$", s)
        if first and first[0].lower().strip(",.'’") in FILLER:
            s = s[first.end():]
        elif last and last[0].lower().strip(",.'’") in FILLER:
            s = s[:last.start()]
        else:
            for w in FILLER_CJK:
                if s.startswith(w):
                    s = s[len(w):]
                    break
                if s.endswith(w):
                    s = s[:-len(w)]
                    break
        if s == was:
            return s


def month_names(languages=()):
    """{month name: 1..12}, from the English names and each language's own (Chinese etc. write numbers: 3月)."""
    import calendar
    out = {}
    lists = [(list(calendar.month_name)[1:], list(calendar.month_abbr)[1:])] + [(x["months"], x["months_short"]) for x in languages]
    for ms in lists:
        for names in ms:
            for i, n in enumerate(names):
                if not re.search(r"\d", n) and len(n.rstrip(".")) >= 3:
                    out.setdefault(n.rstrip(".").lower(), i + 1)
    out.setdefault("sept", 9)
    return out


SEASONS = {  # words in Latin letters; Chinese, Japanese and Korean ones; those that mean it only next to a year or before に
    "spring": (r"spring|springtime|printemps|primavera|frühling|frühjahr", r"春天|春季|봄", "春"),
    "summer": (r"summer|summertime|été|verano|sommer|verão|verao", r"夏天|夏季|여름", "夏"),
    "autumn": (r"autumn|fall|automne|otoño|otono|herbst|outono", r"秋天|秋季|가을", "秋"),
    "winter": (r"winter|wintertime|hiver|invierno|inverno", r"冬天|冬季|겨울", "冬")}
FIRST_MONTH = {"spring": 3, "summer": 6, "autumn": 9, "winter": 12}


def season(name, year=None, south=False):
    """(months, start, end) of a season; the dates only with a year. One that goes over New Year belongs to the year it starts
    in: winter 2022 is December 2022 to February 2023. south: of the equator, where summer starts in December."""
    m = (FIRST_MONTH[name] + 6 * south - 1) % 12 + 1
    ms = [(m + i - 1) % 12 + 1 for i in range(3)]
    if year is None:
        return set(ms), None, None
    return set(), f"{year}-{m:02d}", f"{int(year) + (ms[2] < m)}-{ms[2]:02d}"


def _season(t, q, today):
    """Take a season out of the text: (its name, the year or None). "Summer dress" is something to see; "fall" and "spring" are
    also ordinary words."""
    Y = r"(1[89]\d\d|20\d\d)"
    before = r"(?:in|during|every|en|im|jeden|au|à|em|no|na|chaque|cada|durante|pendant)\s+(?:the\s+|el\s+|la\s+|l[’'])?"
    for name, (latin, cjk, one) in SEASONS.items():
        word = rf"(?<![^\W_])(?:{latin})(?![^\W_])"
        lead = rf"(?:(?<![^\W_]){before})?"
        m = (t.take(lead + word + r",?\s+(?:of\s+|de\s+|del\s+)?" + Y + r"(?![^\W_])") or t.take(lead + r"(?<![^\W_])" + Y + r"\s+" + word)
             or t.take(Y + rf"\s*[年년]?\s*の?\s*(?:{cjk}|{one})に?"))
        if m:
            return name, int(m[1])
        m = t.take(rf"(?<![^\W_])(this|last)\s+{word}")
        if m:
            y = today.year
            while m[1].lower() == "last" and season(name, y, q.south)[2] >= f"{today.year}-{today.month:02d}":
                y -= 1  # the last one that's over
            return name, y
        alone = "" if name == "spring" else rf"|{word.replace('|fall', '')}(?=\s*(?:\0|$|in\s|at\s|with\s))"
        if t.take(rf"(?<![^\W_]){before}{word}|(?:{cjk})に?|{one}に{alone}"):
            return name, None
    return None


def _dates(t, q, months, today):
    """Take the dates out of the text."""
    Y = r"(1[89]\d\d|20\d\d)"
    mon = "(" + "|".join(sorted(map(re.escape, months), key=len, reverse=True)) + r")\.?"
    word = lambda p: r"(?<![^\W_])" + p + r"(?![^\W_])"  # not inside a longer word or number
    lead = r"(?:(?:in|on|from|during|en|im|am|dans|em)\s+)?"

    def put(start, end, label):
        q.start, q.end = start, end
        q.found.append(("date", label, start or end))
    ok = lambda mo, da=1: 1 <= mo <= 12 and 1 <= da <= 31
    # a day
    for p, order in ((word(Y + r"[-/.](\d{1,2})[-/.](\d{1,2})"), (1, 2, 3)), (Y + r"\s*[年년]\s*(\d{1,2})\s*[月월]\s*(\d{1,2})\s*[日号號일]?", (1, 2, 3)),
                     (word(r"(\d{1,2})(?:st|nd|rd|th|\.)?\s+(?:of\s+|de\s+)?" + mon + r",?\s+(?:de\s+)?" + Y), (3, 2, 1)),
                     (word(mon + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+" + Y), (3, 1, 2))):
        m = re.search(p, t.s, re.I)
        if m:
            y, mo, da = (m[i] for i in order)
            mo, da = months.get(mo.lower().rstrip(".")) or int(mo), int(da)
            if ok(mo, da):
                t.take(lead + p)
                d = f"{y}-{mo:02d}-{da:02d}"
                return put(d, d, d)
    s = _season(t, q, today)
    if s:
        ms, q.start, q.end = season(*s, q.south)
        q.months |= ms
        q.found.append(("season", s[0], s))
        if s[1]:
            return None
    # from one year to another
    to = r"(?:-|–|—|~|to|until|and|till|bis|und|a|à|et|y|e|到|至|から)"
    m = t.take(r"(?:between\s+|from\s+|entre\s+|zwischen\s+|de\s+|von\s+)?(?<![^\W_])" + Y + r"\s*[年년]?\s*" + to + r"\s*" + Y
               + r"(?![0-9A-Za-z])\s*[年년]?(?:之间|之間|まで)?")
    if m:
        a, b = sorted((m[1], m[2]))
        return put(a, b, f"{a}–{b}")
    # a month of a year
    for p, order in ((Y + r"\s*[年년]\s*(\d{1,2})\s*[月월]", (1, 2)), (word(Y + r"[-/.](\d{1,2})"), (1, 2)), (word(r"(\d{1,2})[-/.]" + Y), (2, 1)),
                     (word(mon + r",?\s+(?:of\s+|de\s+)?" + Y), (2, 1)), (word(Y + r"\s+" + mon), (1, 2))):
        m = re.search(p, t.s, re.I)
        if m:
            y, mo = (m[i] for i in order)
            mo = months.get(mo.lower().rstrip(".")) or int(mo)
            if ok(mo):
                t.take(lead + p)
                return put(f"{y}-{mo:02d}", f"{y}-{mo:02d}", f"{y}-{mo:02d}")
    # before, after or since a year; a year
    m = t.take(word(r"(before|until|vor|avant|antes de)\s+" + Y)) or t.take(Y + r"\s*[年년]?\s*(以前|之前|より前|이전)")
    if m:
        y = m[2] if m[2].isdigit() else m[1]
        return put(None, f"{int(y) - 1}", f"… {int(y) - 1}")
    m = t.take(word(r"(after|since|nach|seit|après|depuis|después de|desde|depois de)\s+" + Y)) or t.take(Y + r"\s*[年년]?\s*(以后|以後|之后|之後|以来|以來|이후)")
    if m:
        w, y = (m[1].lower(), m[2]) if m[2].isdigit() else (m[2], m[1])
        y = int(y) + (w in ("after", "nach", "après", "después de", "depois de"))
        return put(f"{y}", None, f"{y} …")
    m = t.take(lead + r"(?<![^\W_])" + Y + r"(?:\s*[年년]|(?![^\W_]))")
    if m:
        # "March" may stand apart from its year ("in March with Anna, 2019")
        return put(m[1], m[1], m[1])
    for w, y in ((r"last year|去年|작년|l’année dernière|l'année dernière|el año pasado|letztes jahr|ano passado", today.year - 1),
                 (r"this year|今年|올해|cette année|este año|dieses jahr|este ano", today.year)):
        if t.take(f"(?:{w})" if re.search(f"[{CJK}]", w) and re.search("去年|今年|작년|올해", t.s) else word(f"(?:{w})")):
            return put(str(y), str(y), str(y))
    if s:
        return None
    # a month of any year. "may" and "march" are also ordinary words: only after "in"
    m = re.search(r"(?<!\d)(\d{1,2})\s*[月월]", t.s)
    if m and ok(int(m[1])):
        t.take(r"(?<!\d)(\d{1,2})\s*[月월]")
        q.months.add(int(m[1]))
    else:
        m = re.search(word(r"((?:in|en|im|em|every)\s+)?" + mon), t.s, re.I)
        if m and (m[1] or (len(m[2].rstrip(".")) > 3 and m[2].lower() not in ("march", "mars", "mai"))):
            t.take(word(r"(?:(?:in|en|im|em|every)\s+)?" + mon))
            q.months.add(months[m[2].lower().rstrip(".")])
    if q.months and not s:
        q.found.append(("month", "", min(q.months)))


def parse(text, people, places, months=None, today=None, max_people=5, south=False):
    """people: [(id, name)]; places: {how it's written, in small letters: the place's name in the library}.
    south: seasons as they are south of the equator."""
    q, t = Query(), _Text(_norm(text))
    q.south = south
    low = t.s.lower()
    # people first: a name can hold a place, a month or a year (April, Paris)
    for pid, name in sorted(people, key=lambda x: -len(x[1])):
        n = _norm(name)
        if len(q.people) < max_people and n and n.lower() in low and t.take(_pattern(n)):
            q.people.append(pid)
            q.found.append(("person", name, pid))
    if q.people and t.take(ONLY):
        q.only = True
    _dates(t, q, months or month_names(), today or date.today())
    low = t.s.lower()
    for w in sorted((w for w in places if w in low), key=len, reverse=True):
        if len(q.places) < 3 and w not in FILLER and t.take(r"(?:(?:in|near|at|around)\s+)?" + _pattern(w)):
            if places[w] not in q.places:
                q.places.append(places[w])
                q.found.append(("place", places[w], places[w]))
    q.text = t.rest()
    if q.text:
        q.found.append(("text", q.text, q.text))
    return q


def in_dates(taken, q):
    """Does a photo's date ('2019-03-09 12:00:00' or None) fit?"""
    if not (q.start or q.end or q.months):
        return True
    if not taken or not taken[:4].isdigit():
        return False
    return ((not q.start or taken[:len(q.start)] >= q.start) and (not q.end or taken[:len(q.end)] <= q.end)
            and (not q.months or (taken[5:7].isdigit() and int(taken[5:7]) in q.months)))


def place_words(in_library, other_names):
    """{how it's written: the place's name in the library}. in_library: full names ("Daxing, Beijing, China");
    other_names: {English name: [names in other languages]}."""
    out = {}
    for full in in_library:
        for part in full.split(", "):
            p = part[5:] if part.startswith("Near ") else part
            out.setdefault(p.lower(), p)
            plain = "".join(c for c in unicodedata.normalize("NFD", p) if not unicodedata.combining(c)).lower()
            out.setdefault(plain, p)
    for p in list(dict.fromkeys(out.values())):
        for o in other_names.get(p, ()):
            o = _norm(o).lower()
            # short names in Latin letters are too often ordinary words ("bei", "NYC" is fine)
            if len(o) >= (2 if re.search(f"[{CJK}]", o) else 4):
                out.setdefault(o, p)
    return out
