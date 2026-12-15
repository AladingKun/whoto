"""The languages of the pages. English is written in the code; every other language is one file in lang/, read by
static/i18n.js in the browser:

  name, html, locale      what Settings shows, the page's lang="…", and how numbers are written (Intl)
  months, months_short,   what an English month or weekday on the page becomes
  weekdays
  list                    how a list of names is joined: [", ", " and "]
  wrap                    the Undo button and its messages, around a message translated on its own
  server                  sentences the server writes itself (family problems): see shared.rel_problem_text
  text                    {English: translation} for every text on the pages. In the English, {n} is a number, {x} a
                          name (or names), {m} a month and {w} a weekday; the translation puts them where they go,
                          or uses {1}, {2} … (the 1st, 2nd … of them in the English) to change their order.
"""
import json
from pathlib import Path

_DIR = Path(__file__).resolve().parent / "lang"
ORDER = ("en", "zh", "zh-TW", "es", "fr", "de", "pt", "ja", "ko")
LANGS = {c: json.loads((_DIR / f"{c}.json").read_text(encoding="utf-8")) for c in ORDER if (_DIR / f"{c}.json").exists()}
NAMES = {"en": "English", **{c: L["name"] for c, L in LANGS.items()}}
I18N_ZH = LANGS["zh"]["text"]

# The sentences the server writes itself, in English: the other languages' "server" have the same keys. [[…]] marks
# a relation word (highlighted), {…} what's filled in.
SERVER_EN = {
    "cant_add": "Can’t add this: ",
    "rel": "{a} is {b}’s {role}",
    "loop": "{people} are each other’s [[parents or grandparents]] in a circle ({phrases}). Nobody can be their own [[ancestor]].",
    "loop_would": "{people} would be each other’s [[parents or grandparents]] in a circle ({phrases}). Nobody can be their own [[ancestor]].",
    "parents": "{kids} has [[{count} parents]] ({parents}). A child has [[two at most]].",
    "parents_many": "{kids} have [[{count} parents]] ({parents}). A child has [[two at most]].",
    "parents_would": "{kids} would have [[{count} parents]] ({parents}). A child has [[two at most]].",
    "twice": "{phrases}. Two people can only be [[one kind of family]].",
    "above": "{first}, but {older} is also [[above]] {younger} in the family tree ([[a parent or grandparent]], through the family you set).",
    "role_case": "lower",
    "sep": "; ",  # between the relations in "loop"
    "also": "",  # between the relations in "twice"; empty: the list's " and "
}
