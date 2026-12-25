[← Whoto](../README.md)

# How the code is organised

Whoto is a Python package, `whoto/`, started with `python -m whoto`. Each file is one part of the job:

```
whoto/
├── __main__.py     python -m whoto (runs cli.py)
├── cli.py          the commands: scan, serve, export, backup, cluster, reset, stats, evaluate
├── common.py       settings and paths every part shares
├── models.py       the face models: finder (SCRFD) and reader (ArcFace)
├── images.py       opening photos, small face pictures
├── db.py           the library database (library.db)
├── paths.py        photo folders, Windows / WSL paths, choosing a folder
├── scan.py         scanning folders for new and changed photos
├── grouping.py     grouping faces into people (Chinese whispers, Update groups)
├── family.py       relations between people
├── copies.py       copies of the same photo
├── backups.py      backups of the library
├── export.py       a folder per person
├── places.py       where photos were taken
├── stats.py        library statistics
├── evaluate.py     testing how well grouping works, on confirmed faces
├── search.py       understanding a search: names, places and dates in a sentence
├── look.py         searching by what a photo shows (SigLIP 2)
└── web/            the pages in the browser
    ├── app.py      makes the web app and adds each part below
    ├── shared.py   what the pages share: library connection, page layout, photo grids, background jobs
    ├── security.py only this computer's own Whoto pages may talk to Whoto
    ├── people.py   People, a person's page, Same person?, Review faces
    ├── actions.py  the buttons: name, merge, hide, confirm, move or delete faces, Undo
    ├── photos.py   Photos, a photo's page, thumbnails and face pictures
    ├── browse.py   Photos together, Calendar, Places, search
    ├── find.py     the Search page
    ├── family.py   Family tree and relations
    ├── life.py     someone through the years
    ├── missing.py  Missing photos, folders that moved
    ├── todo.py     To do, Strangers, Unsorted, Duplicate photos
    ├── settings.py Settings, Folders and scanning, Backups, Export
    ├── icons.py    the icons
    ├── langs.py    the languages; each one's text is a file in lang/ (zh.json, zh-TW.json, es.json …)
    └── static/     whoto.css, whoto.js and i18n.js (the pages' look and code)
```

Each part of `web/` has a `register(app, S)` function that adds its pages; `S` holds what `shared.py` made for them
(for example `S.db()` for the library and `S.page()` to wrap a page in the menu and header).

## How the languages work

Pages are written in English in the code and translated in the browser:

1. Settings keeps your language in a cookie. In English, nothing more happens.
2. For another language, `page()` in `shared.py` adds `/i18n/<code>.js`: `static/i18n.js` with the texts of `lang/<code>.json`.
3. The script translates all the text on the page, tooltips and messages included, and whatever is added later.

One translation covers many texts: "1,234 photos" is looked up as `{n} photos`. `{n}` is a number, `{m}` a month, `{w}` a weekday
and `{x}` a name in Chinese characters.

Only the family problem messages are written by the server, because they hold names and lists: see `rel_problem_text()` in `shared.py`,
`SERVER_EN` in `langs.py`, and `server` in each language's file.

**To add or change a text,** write it in English in the code and add it to `text` in every file in `lang/`, then restart Whoto.
The tests compare the languages with `zh.json`, so a text missing there too isn't noticed. To find those, open the page in
another language and type `I18N.miss` in the browser's console.

To add a language, copy `web/lang/es.json`, translate its texts (the notes at the top of `web/langs.py` say how)
and add its code to `ORDER` in `langs.py`; the tests check that nothing is missing. The README comes in the same languages
(`README.<code>.md`, linked at the top of each); the pages in `docs/` are only in English.

The steps in [How it works](how-it-works.md) map to `models.py` (steps 1–3), `scan.py` (running them on your photos) and
`grouping.py` (steps 4–5).

## Tests

Before changing the code, and again after, run the tests (about 20 seconds):

```bash
pip install -r requirements-dev.txt   # once
python -m pytest
```

They build small made-up libraries in a temporary folder, so your own library is never touched. They check scanning, missing and moved photos, grouping, searching, `evaluate`, the family rules,
security checks, backups, export, and that every page loads in every language. With [Node.js](https://nodejs.org) installed they
also check the JavaScript on every page.
