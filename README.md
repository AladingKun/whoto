[![English](https://img.shields.io/badge/English-blue)](README.md)
[![简体中文](https://img.shields.io/badge/%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-lightgrey)](README.zh-CN.md)
[![繁體中文](https://img.shields.io/badge/%E7%B9%81%E9%AB%94%E4%B8%AD%E6%96%87-lightgrey)](README.zh-TW.md)
[![Español](https://img.shields.io/badge/Espa%C3%B1ol-lightgrey)](README.es.md)
[![Français](https://img.shields.io/badge/Fran%C3%A7ais-lightgrey)](README.fr.md)
[![Deutsch](https://img.shields.io/badge/Deutsch-lightgrey)](README.de.md)
[![Português](https://img.shields.io/badge/Portugu%C3%AAs-lightgrey)](README.pt-BR.md)
[![日本語](https://img.shields.io/badge/%E6%97%A5%E6%9C%AC%E8%AA%9E-lightgrey)](README.ja.md)
[![한국어](https://img.shields.io/badge/%ED%95%9C%EA%B5%AD%EC%96%B4-lightgrey)](README.ko.md)

# Whoto

### Find the people in your memories.

A private, AI-powered photo organiser that runs entirely on your computer. No cloud, no account, no subscription. **Your photos stay yours.**

![The People page: everyone Whoto found, with their names](docs/images/people.jpg)

## What it does

- **Finds everyone in your photos** and groups them by person. You give the names, and Whoto gets better with every answer.
- **Shows someone through the years:** their best photo of every year, from first steps to today.
- **Search as you would say it:** “Anna and Ben in Beijing in 2019”, or “beach at sunset”.
- **Photos, Calendar, Places:** every photo by date, on a calendar, or on a map. **Photos together** finds the ones with two or more people.
- **Family:** set a few relations and Whoto draws the family tree, working out the rest.
- **Careful with your work:** automatic backups, **Undo** for almost everything, and names that stay when a drive is away or a folder moves.
- **Also:** duplicate photo finder, export to folders, light and dark, and nine languages: English, 简体中文, 繁體中文, Español, Français, Deutsch, Português, 日本語 and 한국어.

| Through the years | Search | Family |
|---|---|---|
| ![Someone's best photo of every year](docs/images/years.jpg) | ![A search with names, a place and a date](docs/images/search.jpg) | ![The family and its relations](docs/images/family.jpg) |

<sub>The family in these pictures is invented and drawn.</sub>

## Private by design

- **Everything runs on your computer.** Your photos, faces and names are never uploaded.
- **Your photos are only ever read:** never changed, moved or deleted.
- **What does use the internet:** downloading the AI models and a list of towns, once each, and the map pictures on Places. The map server sees which part of the map you look at,
  not your photos. **Settings → Map: Offline only** turns that off.

## Quick start

You need **Python 3.9 or newer**. These steps are for Windows with [Miniconda](https://docs.conda.io/en/latest/miniconda.html),
which is what `Start Whoto.bat` expects.

**1. Install (once).** In a terminal:

```bash
git clone https://github.com/AladingKun/whoto.git
cd whoto
conda create -n whoto python=3.12 -y
conda activate whoto
pip install -r requirements.txt
```

**2. Start.** Double-click **`Start Whoto.bat`**. Your browser opens at http://localhost:8765.
Keep the black window open while you use Whoto; close it to stop.

**3. Add your photos.** Click **Add your photo folder**, type its path (for example `D:\Photos`) and press **Enter**.
Whoto scans the folder and groups the faces. The first scan downloads the face models once (about 280 MB).

<details>
<summary><b>Other ways to install and run</b> (plain Python, macOS/Linux, terminal commands)</summary>

With plain Python instead of conda:

```bash
cd whoto
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
python -m whoto serve
```

Everything can also be done from a terminal, in the Whoto folder:

```bash
python -m whoto scan "D:\Photos"     # scan (several folders are fine). Run it again any time: only new or changed photos are read
python -m whoto serve                # open the web page to browse, name and fix people
python -m whoto export "D:\People" --mode copy    # a folder per named person (or: csv / hardlink / symlink)
python -m whoto backup               # make a backup now (backup --list shows them)
```

A library used in WSL works on Windows too: at the first start its photo paths are changed to Windows paths
(`/mnt/d/Media` becomes `D:\Media`, after saving a backup), and back again if you run it in WSL.

</details>

<details>
<summary><b>Make it faster with a graphics card (GPU)</b></summary>

Swap the `onnxruntime` package for one of these. Whoto picks the GPU on its own; the first lines of a scan say what it runs on.

- **NVIDIA (Windows/Linux/WSL):** `pip uninstall onnxruntime && pip install "onnxruntime-gpu[cuda,cudnn]"`
  (the `[cuda,cudnn]` part installs the NVIDIA libraries it needs; without it Whoto falls back to the CPU)
- **Any GPU on Windows (AMD/Intel/NVIDIA):** `pip uninstall onnxruntime && pip install onnxruntime-directml`

**How fast is a scan?** About 2–5 photos a second on a laptop CPU, and over 100 a second on a modern NVIDIA GPU
(about 140 a second on an RTX 4070). Stop a scan any time (Ctrl+C or **Stop**); the next scan carries on where it left off.

</details>

## How it works

1. **Find faces.** One AI model finds every face, and a second one turns each face into 512 numbers that are alike for the same person.
2. **Group them.** Faces with similar numbers become groups, one for each person.
3. **Learn from you.** You name a group and confirm faces. They become examples that Whoto compares other faces with, so new photos sort themselves.

On the author's library of 169,000 faces, naming the 25 biggest groups put 91% of the checked faces under the right name.
[How it works, with diagrams](docs/how-it-works.md) · [Methodology: models, formulas and measurements](docs/methodology.md)

## Your first hour with Whoto

1. **Scan your photos** (see [Quick start](#quick-start)).
2. **Open To do** at the top of the menu and work from the top down. It lists what's left, with a button for each:
   - **Groups to name:** start here. Name the biggest groups first: about 25 names, then **Update groups**, sort most of a library.
   - **Same person?** Is this group the same person as that one? One click merges them.
   - **Faces to check:** faces in your named people that Whoto is unsure about.
   - **Duplicate photos**, **Strangers to clean up** and **Unsorted faces** (optional).
   - **Update groups:** run it after a batch of changes. Named people pull the right faces towards them, so quality improves as you go.
3. **Made a mistake?** Press **↶ Undo** (or Ctrl+Z).

## Documentation

| | |
|---|---|
| [Guide to every page](docs/guide.md) | Everything you can do, page by page, and settings for advanced users |
| [How it works](docs/how-it-works.md) | From photo to person, with diagrams |
| [Methodology](docs/methodology.md) | For researchers: models, formulas, evaluation, limits and references |
| [Development](docs/development.md) | How the code is organised, languages and tests |

## Troubleshooting

- **The page doesn't open:** Whoto isn't running, or something else uses port 8765. Start it again, or run
  `python -m whoto serve --port 8766` and open that port instead.
- **"Couldn't read … folders or files"** in the black window: a drive dropped out, or Whoto isn't allowed to open them. Their photos
  stay in the library. Reconnect the drive and scan again.
- **Photos disappeared after a scan:** their files weren't there, for example because a drive wasn't connected. Nothing is lost: see
  **Folders → Missing photos**. Connect the drive and scan again, and they come back with their names.
- **The drive has another letter, or a folder moved:** on **Folders**, use **⋯ → The folder moved…**.
- **Something looks wrong after a change:** **↶ Undo** (Ctrl+Z) takes back the last steps. For bigger problems, restore a backup.
- **"Couldn't open the folder: Exec format error"** (Show in folder, in WSL): WSL can't start Windows programs when systemd is on.
  Fix it once in a WSL terminal: `echo ':WSLInterop:M::MZ::/init:PF' | sudo tee /usr/lib/binfmt.d/WSLInterop.conf`,
  then run `wsl --shutdown` in Windows PowerShell and start Whoto again.

## Where your data lives

Everything is kept in the Whoto folder (the one holding `Start Whoto.bat`), so moving or backing up the folder takes your data with it:

| File or folder | What's in it |
|---|---|
| `library.db` | All faces, names and answers, in one SQLite file |
| `library.faces.npz` | A copy of the face numbers, for speed (rebuilt if deleted) |
| `library.look.db` | What each photo shows, as numbers, if you turned that search on (made again if deleted) |
| `backups/` | Automatic backups (about 1 GB each for 80,000 photos) |
| `models/` | The face models |
| `places/` | The list of towns, for place names, and the offline map |
| `cache/` | Thumbnails |

Use `--db path\to\other.db` to keep separate libraries. Your photos are never modified, moved or uploaded.
The only things Whoto fetches from the internet are the face models and the list of towns (once each), the search model if you turn on searching
by what's in the photo (once), and the map pictures on Places.

## Credits and licences

- **Face models:** [InsightFace](https://github.com/deepinsight/insightface) `buffalo_l` (SCRFD and ArcFace), downloaded from InsightFace
  on first use. They are licensed for **non-commercial use only**, so Whoto is a free, personal tool. The Accurate finder is a build of
  SCRFD-34G hosted by the [Immich](https://immich.app) project.
- **Search model:** [SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-224) by Google (Apache 2.0), in the ONNX version by the
  [ONNX Community](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX), downloaded if you turn on searching by what's in the photo.
- **Place names:** [GeoNames](https://www.geonames.org) (CC BY 4.0).
- **Maps:** © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, drawn with [Leaflet](https://leafletjs.com).
