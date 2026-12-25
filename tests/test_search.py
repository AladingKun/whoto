"""Searching with a sentence: names, places and dates are found in it, in several languages."""
from datetime import date

import pytest

import whoto
from whoto.search import in_dates, month_names, parse, place_words
from whoto.web.langs import LANGS

PEOPLE = [(1, "Anna"), (2, "Ben"), (3, "Anna Lee"), (4, "张三"), (5, "李四"), (6, "April"), (7, "张三丰")]
PLACES = place_words(["Daxing, Beijing, China", "Near Kunming, Yunnan, China", "Paris, Île-de-France, France", "São Paulo, Brazil"],
                     {"Beijing": ["北京", "Pékin", "bei"], "Paris": ["パリ", "巴黎"], "Kunming": ["昆明"]})
MONTHS = month_names([LANGS[c] for c in LANGS])


def ask(s):
    return parse(s, PEOPLE, PLACES, MONTHS, today=date(2026, 12, 24))


@pytest.mark.parametrize("text, people, places, start, end, rest", [
    ("Photos of Anna and Ben in Beijing in 2019", [1, 2], ["Beijing"], "2019", "2019", ""),
    ("anna's photos", [1], [], None, None, ""),
    ("Anna Lee", [3], [], None, None, ""),
    ("Annabel", [], [], None, None, "Annabel"),
    ("张三和李四2019年在北京的照片", [4, 5], ["Beijing"], "2019", "2019", ""),
    ("张三丰", [7], [], None, None, ""),
    ("2019年3月在昆明", [], ["Kunming"], "2019-03", "2019-03", ""),
    ("2019年3月9日", [], [], "2019-03-09", "2019-03-09", ""),
    ("Ben, March 2019", [2], [], "2019-03", "2019-03", ""),
    ("Ben on March 9, 2019", [2], [], "2019-03-09", "2019-03-09", ""),
    ("9 March 2019", [], [], "2019-03-09", "2019-03-09", ""),
    ("2019-03", [], [], "2019-03", "2019-03", ""),
    ("Anna 2015-2019", [1], [], "2015", "2019", ""),
    ("Anna between 2015 and 2019", [1], [], "2015", "2019", ""),
    ("2015年到2019年的张三", [4], [], "2015", "2019", ""),
    ("Ben before 2015", [2], [], None, "2014", ""),
    ("Ben after 2015", [2], [], "2016", None, ""),
    ("Ben since 2015", [2], [], "2015", None, ""),
    ("张三2015年以后", [4], [], "2015", None, ""),
    ("去年在北京", [], ["Beijing"], "2025", "2025", ""),
    ("Ben last year", [2], [], "2025", "2025", ""),
    ("April in Paris", [6], ["Paris"], None, None, ""),
    ("fotos de Ben en marzo de 2019", [2], [], "2019-03", "2019-03", ""),
    ("photos de Ben à Pékin en février 2019", [2], ["Beijing"], "2019-02", "2019-02", ""),
    ("Fotos von Ben mit Anna im Dezember 2019", [2, 1], [], "2019-12", "2019-12", ""),
    ("sao paulo", [], ["São Paulo"], None, None, ""),
    ("photos at the beach during sunset", [], [], None, None, "beach during sunset"),
    ("Anna with a dog on the beach in 2019", [1], [], "2019", "2019", "dog on the beach"),
    ("在海边的日落", [], [], None, None, "海边的日落"),
    ("2 dogs", [], [], None, None, "2 dogs"),
    ("photos", [], [], None, None, ""),
    ("2019年に北京でAnna", [1], ["Beijing"], "2019", "2019", ""),
    ("Anna和Ben在北京", [1, 2], ["Beijing"], None, None, ""),
])
def test_sentences(text, people, places, start, end, rest):
    q = ask(text)
    assert (sorted(q.people), q.places, q.start, q.end, q.text) == (sorted(people), places, start, end, rest)


def test_a_month_of_any_year_and_only():
    assert ask("Anna in March").months == {3}
    assert ask("8月的张三").months == {8}
    assert ask("may flowers").months == set() and ask("may flowers").text == "may flowers"
    assert ask("just Anna and Ben").only and ask("只有张三").only and not ask("Anna and Ben").only
    assert not ask("just flowers").only


@pytest.mark.parametrize("text, yes, no", [
    ("2019", "2019-12-31 23:59:59", "2020-01-01 00:00:00"), ("2019-03", "2019-03-31 10:00:00", "2019-04-01 00:00:00"),
    ("2015-2019", "2015-01-01 00:00:00", "2014-12-31 00:00:00"), ("before 2015", "2014-12-31 00:00:00", "2015-01-01 00:00:00"),
    ("in march", "2003-03-05 00:00:00", "2003-04-05 00:00:00")])
def test_dates_fit(text, yes, no):
    q = ask(text)
    assert in_dates(yes, q) and not in_dates(no, q) and not in_dates(None, q)


def test_nothing_strange_breaks_it():
    for s in ("", "   ", "(((", "\\", "[a-", "%", "'", "2019-99-99", "99月", "\0", "的", "a" * 5000):
        ask(s)
    assert not ask("") and whoto is not None
