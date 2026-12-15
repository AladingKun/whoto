**English** · [简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · [Português](README.pt-BR.md) · [日本語](README.ja.md) · [한국어](README.ko.md)

# Whoto

**Who's in your photos, found by private AI.**

Whoto sorts your photo library by the people in it, like the "People" view in iCloud or Google Photos.
The difference: **everything runs on your own computer.** Your photos and face data never leave it.

- **People:** everyone found in your photos, ready to name, merge, hide or clean up. A **To do** list walks you through it.
- **Photos, Calendar, Places:** browse every photo by date, on a calendar, or on a map.
- **Photos together:** find photos that two or more people are both in.
- **Family:** set a few relations and Whoto draws the family tree, working out the rest.
- **Also:** duplicate photo finder, export to folders, automatic backups, and **Undo** for almost everything.
- In English, 简体中文 (Simplified Chinese), 繁體中文 (Traditional Chinese), Español, Français, Deutsch, Português, 日本語 or 한국어; light or dark.

Your photos are only ever read: never changed, moved or uploaded.

---

## Contents

- [Quick start](#quick-start)
- [How it works](#how-it-works) (with diagrams)
- [Your first hour with Whoto](#your-first-hour-with-whoto)
- [Guide to every page](#guide-to-every-page)
- [Settings for advanced users](#settings-for-advanced-users)
- [Troubleshooting](#troubleshooting)
- [Where your data lives](#where-your-data-lives)
- [How the code is organised](#how-the-code-is-organised)
- [Tests](#tests)
- [Credits and licences](#credits-and-licences)

---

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

---

## How it works

Whoto does the same job as the "People" feature in phone photo apps, in five steps.

```mermaid
flowchart TD
    A["Your photo folders"] --> B["1. Find faces"]
    B --> C["2. Straighten each face"]
    C --> D["3. Turn each face<br/>into 512 numbers"]
    D --> E[("library.db")]
    E --> F["4. Group look-alike<br/>faces into people"]
    F --> G["People page"]
    G -- "you name, confirm<br/>and fix faces" --> H["5. Update groups,<br/>learning from you"]
    H --> G
```

### 1. Find faces

A face detector called **SCRFD** looks at each photo and draws a box around every face. For each face it also marks
**5 points** (both eyes, the nose and the two corners of the mouth) and gives a **score**: how sure it is that this is a face.

Each photo gets two looks:

- **The normal look** at the whole photo, shrunk to 640 pixels.
- **A close-up look** for faces too big for the normal look, such as a face that fills the photo or has its chin cut off.
  The photo is shrunk with a border around it, which finds them every time. This adds about 10–15% to a scan.

```mermaid
flowchart TD
    P["A photo"] --> R["Open it, turned the right way up<br/>(at most 2048 pixels)"]
    R --> N["Normal look"]
    R --> X["Close-up look"]
    N --> F["Faces: a box, 5 points and a score each"]
    X --> F
    F --> S["Saved with a small picture of each face"]
```

Photos already scanned and unchanged since are skipped, so a second scan only reads new and changed photos.

### 2. Straighten each face

People tilt their heads and stand at different distances. Using the 5 points, each face is turned, scaled and cropped to a
**112 × 112 pixel** picture with the eyes, nose and mouth always in the same place. Whoto also works out how far each face is
**turned to the side**; side-on faces are never picked as anyone's picture.

### 3. Turn each face into 512 numbers

A face recognition model called **ArcFace** reads each straightened face and gives back **512 numbers** (an "embedding").
It was trained so that **photos of the same person give similar numbers**, and different people give different ones.

Two faces are compared by how similar their numbers are, from **−1** (opposite) to **1** (identical).
Two photos of the same person usually score **above 0.5**; two different people usually score much lower.

```mermaid
graph LR
    A1(("Anna<br/>photo 1")) ---|0.72| A2(("Anna<br/>photo 2"))
    A2 ---|0.64| A3(("Anna<br/>photo 3"))
    A1 ---|0.58| A3
    B1(("Ben<br/>photo 1")) ---|0.70| B2(("Ben<br/>photo 2"))
    A3 -. "0.21: too weak, ignored" .- B1
```

*An example: lines show how similar two faces are. Only links of 0.5 or more count.*

### 4. Group look-alike faces into people

Now Whoto has a pile of faces and needs to split them into people. It does this in two steps:

1. **Link each face to its closest look-alikes.** For every face, Whoto finds the 20 most similar faces and keeps the links of **0.5 or more**.
   Two faces in the same photo are only linked if they are clearly the same person (a mirror or a collage), because one person
   is rarely in a photo twice.
2. **Split the web of links with "Chinese whispers".** Every face starts as its own group. Then, round after round, each face
   joins the group that its links pull hardest towards (the group with the highest total of link strengths). Groups spread
   through tightly linked faces like a whisper passed around a room, and stop at weak links. After a few rounds nothing changes,
   and the groups are done.

```mermaid
flowchart LR
    S["Every face is<br/>its own group"] --> R["Each face joins the group<br/>its strongest links point to"]
    R --> Q{"Did any face<br/>change group?"}
    Q -- yes --> R
    Q -- no --> D["Done: each group<br/>is one person"]
```

A group with **3 or more faces** becomes a person on the People page. Smaller groups, and faces that are **small (under 40 pixels)
or unclear (score under 0.65)**, go to **Unsorted faces**, where you can sort them by hand.

### 5. Update groups, learning from you

Grouping is never perfect, so Whoto learns from what you do. Naming a person, confirming faces, or answering **Same person?**
all feed into the next **Update groups** (on To do):

```mermaid
flowchart TD
    A["Faces you confirmed"] --> T["Each named person's trusted faces:<br/>confirmed ones, plus faces that came with<br/>the group and agree with their neighbours"]
    T --> M["Every other face is compared<br/>with all trusted faces"]
    M --> Q1{"Close to at least 2 trusted<br/>faces of one person (0.5+)?"}
    Q1 -- yes --> J["Joins that person"]
    Q1 -- no --> Q2{"Matches their confirmed faces<br/>from within 2 years? (0.45+)"}
    Q2 -- yes --> J
    Q2 -- no --> C["Grouped with the other leftovers<br/>(Chinese whispers, as in step 4)"]
    C --> N["3+ faces: a new unnamed group<br/>fewer: Unsorted faces"]
```

A few rules keep one mistake from turning into many:

- **Faces you confirm never move.** Not at an update, not at a rescan.
- **Faces Whoto added on its own** (marked *auto*) are never trusted, and must earn their place again at every update.
  A wrong face can't pull in more wrong faces.
- **Each look of a person backs itself up.** A person can look very different as a child and as an adult. A face is trusted when it
  agrees with its closest neighbours in the group, not with an "average" face, so no look gets pushed out.
- **Unclear faces don't vouch for anyone.** The back of a head or a blurred face looks alike to the model whoever it is. Such faces can
  join a person, but aren't used to recognise others. (On this author's library they were 5% of the faces but 75% of the mix-ups;
  leaving them out cut mix-ups in a test from 13 to 0.)
- **Growing up.** Children change, and a face matches the same person's photos from nearby years best. A face that just misses the
  usual bar can still join a person if it matches their confirmed faces from within 2 years of the photo, and clearly no one else.
- **A face only leaves a named person for a better place:** another named person it fits clearly better, or a group that is mostly
  someone else.
- **One person per photo, usually.** Whoto only adds a second face of someone to a photo they're already in if it clearly looks like
  their other face there (a collage or a mirror). Faces you put there yourself always stay.

**Same person?** questions come from comparing whole groups: Whoto asks about pairs of groups that look alike but never appear in the same
photo (two people side by side in photos are two different people).

---

## Your first hour with Whoto

1. **Scan your photos** (see [Quick start](#quick-start)).
2. **Open To do** at the top of the menu and work from the top down. It lists what's left, with a button for each:
   - **Same person?** Is this group the same person as that one? One click merges them.
   - **Groups to name:** the biggest unnamed groups. Name your family and friends first.
   - **Faces to check:** faces in your named people that Whoto is unsure about.
   - **Duplicate photos**, **Strangers to clean up** and **Unsorted faces** (optional).
   - **Update groups:** run it after a batch of changes. Named people pull the right faces towards them, so quality improves as you go.
3. **Made a mistake?** Press **↶ Undo** (or Ctrl+Z).

---

## Guide to every page

Click a section to open it.

<details>
<summary><b>People</b>: naming, merging and fixing groups</summary>

- **People** shows each group of faces Whoto thinks is one person. Click one and type a name.
  **Sort** by **Most photos**, **Name** or **Recently seen** (who's in your newest photos). Your choice is remembered.
- **Hover a card** for four small buttons that work without reloading the page:
  - **★** (top left): make a named person a favourite. Favourites always come first.
  - **Picture** (top right): choose the face shown for them.
  - **✎** (bottom right): type a name in place. An existing person's name merges the two (it asks first).
    **Enter** saves, **Esc** cancels.
  - **Hide** (bottom left): the card goes away at once (**Unhide** on People → Hidden).
- **Naming a person locks it in:** later scans add new photos of them automatically.
- **Choosing a picture:** click **✎** on the picture, or the picture on the person's page, and pick one of their clearest faces.
  Or right-click any face of them and choose **Use as … picture**.
- **Naming or merging a group doesn't vouch for every face in it.** A named person has three kinds of faces:
  - **Confirmed ✓:** faces you confirmed, moved or assigned yourself. They never move.
  - **Came with the group** when you named or merged it. The ones that agree with others in the group are trusted.
    When you merge, a face that looks like neither group comes in as *auto* instead.
  - **auto:** faces Whoto added on its own. Never trusted, and checked again at every update.
- **At a group update** a face that isn't confirmed only leaves a named person for a better place. A person's page shows what joined or left.
- **Review faces:** faces that might not be the person are marked **check**.
  - **Least sure first** finds faces that don't belong; **Most sure first** lets you confirm whole pages quickly.
  - Click faces to select them (**shift-click** selects a range), then **Not this person** or **Move to…**.
  - **Confirm selected**, or **Confirm whole page** to confirm every face you didn't select.
  - Tabs: **Not confirmed** and **Confirmed ✓**.
- **Same person?** shows one person at a time with every group that might be them, likeliest first.
  Click the groups that are them (**Select very likely** picks the likeliest), then **Yes for selected, No for the rest**.
  **Pairs** shows one question at a time instead.
- **Look-alikes** (a tab on a person's page): faces that look like them but aren't in their group. Handy for telling relatives apart.
  Pick the right ones and click **Yes**, or **Not *name*** so they aren't shown again.
- **Same person split in two?** Give both groups the same name, or use **Merge into…**.
- **Unsorted faces:** faces seen fewer than 3 times, or small or blurry. Tabs: **Worth a look** (clear faces in photos with people
  you named, often relatives and friends), **Other clear faces**, **Small or unclear** and **All**.
  **Show by photo** gives one row per photo, with one **Delete** button for all its unsorted faces.
- **Strangers to clean up** (on To do): unnamed groups, fewest photos first, mostly people in the background.
  **Groups seen on one day only** count as strangers too (a tour guide, wedding guests); they get a **one day** tag.
  Filter by size, select the groups you don't know, then **Hide selected** or **Delete their faces…**.
  **Hide all N in this list** hides every group the filter shows, in one step.
- **⋯ More** (on a person's page): **Merge into…**, **Hide**, **Break up group** (keep the faces, drop the group) and
  **Delete all faces…** (for a group of strangers; asks first).
- **Hide** keeps strangers out of the list, also as new photos come in.
- **A person can be in a photo more than once** (a collage, a mirror, a photo of a photo). Faces you put there yourself always stay.
  When Whoto sorts on its own, it only adds a second face that clearly looks like their other face in that photo.
- **Finding people:** wherever you type a name, suggestions appear as you type (part of a name is enough).
  **↑↓** and **Enter** pick one, or choose **＋ New person**. Press **/** to jump to the **Find a person** box.
- **Selecting:** on Review faces, Unsorted, Strangers and Look-alikes, the bar at the top shows what you can do once you select something.
  **Show N per page** shows more at once (for example 1,000 faces).
- **Undo** (**↶ Undo** or Ctrl+Z) takes back your last change, up to 50 steps. **Update groups** clears the history, because faces move around.
- **Keyboard keys** are shown on the buttons (for example Strangers **A/C/H/D**, Same person? **1–9, Y, O, S**).

</details>

<details>
<summary><b>Photos, the viewer and a photo's page</b></summary>

- **Photos:** every photo in one long list, newest first (or **Oldest first**), grouped by month, with **Jump to…** a year.
  More photos load as you scroll.
- **The viewer:** click any photo to see it full screen.
  - **← →** (or swipe) for the previous or next photo, **F** shows or hides names on faces, **Esc** closes.
  - **Show in folder** (or **O**) opens the folder in File Explorer with the photo selected.
  - **Zoom:** mouse wheel or pinch to zoom where the pointer is, drag to move, double-click to zoom in and again (or **0**) to fit.
- **A photo's page** (**Details** in the viewer) has the photo and a panel beside it:
  - **People:** every face with its name, **Name…** for faces without one, **✓ Yes** for names Whoto guessed, **Not them?** to fix one.
  - **When**, **Where** (place and a small map), **Camera** (camera, lens, exposure, size) and **File** (folder, copies of this photo).
  - Under the photo: photos from the **Same day** and **Nearby** (within 1 km).
- **Right-click a face box** to fix just that face: **Name this face…**, **✓ Yes, this is …**, **Remove from …** or **Delete this face**
  (for things that aren't faces; it doesn't come back on a rescan).
- **Select faces in a photo:** click face boxes (they turn blue), then **Delete the N selected faces**, or right-click for
  **Keep selected, delete the other N** (handy for your family in a crowd).
- **Delete all faces** (the **Delete** key in the viewer): for photos of people you don't know. **Undo** brings them back.
- **Find more faces:** looks at one photo again more closely (small, far-away and close-up faces). Names are kept.
- **Add a face** (**A** in the viewer): drag a box around a face Whoto missed, then type who it is.
- **Photos without people** (link on Places): every photo with no faces found, to check for missed ones.

</details>

<details>
<summary><b>Calendar, Places, Photos together and search</b></summary>

- **Calendar:** your photos by date, in four levels (**Calendar › 2018 › September › 2 September**).
  - **Calendar:** **On this day** (today's date in earlier years), then a card for every year.
  - **A year:** twelve small months, each day shaded by how many photos (darker is more).
  - **A month:** a big calendar with a photo from each day.
  - **A day:** all its photos, and **Who** is in them.
  - **‹ ›** or **← →** go to the year, month or day before and after.
  - Type a name at the top to see the calendar of just that person; add up to 5 people to see only the days they're **all** in.
  - Photos without a date aren't on the calendar; the page says how many.
- **Places:** a map of where your photos were taken, from the location phones save in each photo.
  - Photos are grouped into bubbles; click one to zoom in. The photos in view are listed under the map.
  - Type a name at the top to see only their photos; add up to 5 people to see where they were together.
  - Place names are worked out on your computer from a list of the world's towns (GeoNames, downloaded once, 3.5 MB).
  - The map pictures come from OpenStreetMap: it sees which part of the map you look at, not your photos or their locations.
    **Without internet** Whoto draws a plainer map itself. **Settings → Map: Offline only** always uses it.
- **Photos together** (also the **Who?** box on Photos): photos that several people (up to 5) are all in.
  **Just them** shows only photos with no one else in them.
- **The search box at the top** finds people, dates and places: a year (`2015`), a month (`March 2015`, `2015-03`, `2015年3月`),
  a day (`2015-03-09`), or part of a place's name (`beij`).
- **Show: All photos · With people · With people you named** (on Places and day pages) leaves out photos without people.

</details>

<details>
<summary><b>Family</b>: relations and the family tree</summary>

- **Family** (a tab on a named person's page): pick a relation (parent, child, sibling, half-sibling, step-sibling, spouse, ex-spouse,
  grandparent, grandchild, aunt or uncle, niece or nephew, cousin, relative) and type a name.
  It reads both ways: "Parent: Anna" on Ben's page shows "Child: Ben" on Anna's.
- **Worked out automatically** (marked, with the reason): a parent's parent is a grandparent, a parent's sibling an aunt or uncle, their
  children cousins, children of one person are siblings, and so on. If Ben is Anna's child and Cara is Ben's sibling, Cara is Anna's child.
  The two parents of a child are taken to be a couple, unless you set them as **ex-spouses**.
  Half- and step-siblings, exes and other relatives pass nothing on. **×** on a worked-out one stops it coming back.
- **Impossible relations are refused**, with the reason: nobody can be their own ancestor, a child has at most two parents,
  and a sibling, spouse or cousin can't also be an ancestor. Marrying a cousin, step-sibling or sibling-in-law is allowed.
  **Family → Problems** lists older mistakes, with **Remove** for each.
- **Family → Family tree:** one person's family. Arrows go **down** or **up a level**: **Close family**, **+ Grandparents**,
  **+ Aunts, uncles & cousins**, **+ In-laws**. Click someone and **Show their family** to move the tree to them.
- **Family → Relations:** the whole family as a web you can drag around, each relation coloured by kind.
- Merging groups keeps their relations, and **Undo** takes back adding or removing one.

</details>

<details>
<summary><b>Folders and scanning</b></summary>

- **Settings → Folders and scanning** lists the folders Whoto looks in, with how many photos and faces each has.
  - **Add a folder** and it's scanned right away. **Scan for new photos** finds new, changed and deleted photos.
  - Scans run in the background with a progress bar; **Stop** keeps what's done. Groups are updated afterwards.
  - **⋯ → Take out of Whoto…** removes a folder's photos and faces from the library (asks first and saves a backup; files aren't touched).
- **Face finder** (on Settings):
  - **Standard** (SCRFD-10G): the fastest.
  - **Accurate** (SCRFD-34G): about half as fast, finds about 6% more faces (sideways and upside-down ones, small ones in the background).
    Downloads 39 MB once.
- **Full rescan…** (on Folders): reads every photo again with the chosen finder (about 35 minutes for 80,000 photos with Accurate).
  Faces of named people and faces you confirmed are kept exactly as they are.
- Scans decode big JPEGs at half size (at least 1,400 pixels), about 15% faster with the same faces found.

</details>

<details>
<summary><b>Duplicate photos, Export and Backups</b></summary>

- **Duplicate photos** (on To do): the same photo in more than one folder counts everyone in it twice.
  Whoto finds copies by comparing the faces and then the whole photo, so shots taken a second apart aren't mixed up with copies.
  - **Copies** shows each set with the best one marked **Keep** (the biggest; click another to keep that instead).
  - **Leave out the others** moves names and confirmations to the photo you keep. **Your files aren't touched**, and Undo brings them back.
  - **Nearly the same shot** lists photos that may be different shots: look before leaving any out.
  - **Not copies** stops a set showing again; **Left out** lists every copy, with **Bring back**.
- **Export** (**Export…** on People, or **⋯ More → Export their photos…** on a person's page): type a folder, then
  **Copy the photos** (a folder per person), **Link the photos** (takes no space, same drive only) or **Just a list** (`people.csv`).
  Exporting again only adds what's new.
- **Backups:** a copy of the library (everything you sorted, not your photos) is saved in `backups/` once a day, and before big steps
  such as taking a folder out or updating groups. The newest 2 are kept (change it in **Settings**), plus any you make with **Back up now**.
  To go back to one, stop Whoto and run `python -m whoto backup --restore "NAME"` (`backup --list` shows them).
- **Start over:** `python -m whoto reset --yes` removes every group, name and answer (photos and faces stay) and groups again from
  scratch. It saves a backup first.

</details>

<details>
<summary><b>Settings</b></summary>

- **Language:** English, 简体中文 (Simplified Chinese), 繁體中文 (Traditional Chinese), Español, Français, Deutsch, Português, 日本語 or 한국어.
- **Appearance:** Light, Dark, or Same as system.
- **Face finder:** Standard or Accurate (see Folders and scanning).
- **Map:** Online (OpenStreetMap pictures) or Offline only (nothing goes over the internet).
- **Backups:** how often (every day, every week, or only before big steps) and how many to keep (1, 2, 3, 5 or 10).

</details>

---

## Settings for advanced users

The grouping settings, from the terminal:

| Setting | Default | What it does |
|---|---|---|
| `--threshold` | 0.50 | How similar two faces must be to count as one person. Higher: fewer mix-ups, more split groups. |
| `--min-faces` | 3 | How many faces a group needs to show on People. |
| `--det-size` (scan) | 640 | The size photos are shrunk to for finding faces. Bigger finds smaller faces in group shots, but is slower. |

```bash
python -m whoto cluster --threshold 0.55        # stricter
python -m whoto cluster --min-faces 2           # also make groups for people seen twice
python -m whoto scan "D:\Photos" --det-size 960
python -m whoto stats
```

Start with the defaults. Name your main people first, then update groups.

---

## Troubleshooting

- **The page doesn't open:** Whoto isn't running, or something else uses port 8765. Start it again, or run
  `python -m whoto serve --port 8766` and open that port instead.
- **Something looks wrong after a change:** **↶ Undo** (Ctrl+Z) takes back the last steps. For bigger problems, restore a backup.
- **"Couldn't open the folder: Exec format error"** (Show in folder, in WSL): WSL can't start Windows programs when systemd is on.
  Fix it once in a WSL terminal: `echo ':WSLInterop:M::MZ::/init:PF' | sudo tee /usr/lib/binfmt.d/WSLInterop.conf`,
  then run `wsl --shutdown` in Windows PowerShell and start Whoto again.

---

## Where your data lives

Everything is kept in the Whoto folder (the one holding `Start Whoto.bat`), so moving or backing up the folder takes your data with it:

| File or folder | What's in it |
|---|---|
| `library.db` | All faces, names and answers, in one SQLite file |
| `library.faces.npz` | A copy of the face numbers, for speed (rebuilt if deleted) |
| `backups/` | Automatic backups (about 1 GB each for 80,000 photos) |
| `models/` | The face models |
| `places/` | The list of towns, for place names, and the offline map |
| `cache/` | Thumbnails |

Use `--db path\to\other.db` to keep separate libraries. Your photos are never modified, moved or uploaded.
The only things Whoto fetches from the internet are the face models and the list of towns (once each), and the map pictures on Places.

---

## How the code is organised

Whoto is a Python package, `whoto/`, started with `python -m whoto`. Each file is one part of the job:

```
whoto/
├── __main__.py     python -m whoto (runs cli.py)
├── cli.py          the commands: scan, serve, export, backup, cluster, reset, stats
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
└── web/            the pages in the browser
    ├── app.py      makes the web app and adds each part below
    ├── shared.py   what the pages share: library connection, page layout, photo grids, background jobs
    ├── security.py only this computer's own Whoto pages may talk to Whoto
    ├── people.py   People, a person's page, Same person?, Review faces
    ├── actions.py  the buttons: name, merge, hide, confirm, move or delete faces, Undo
    ├── photos.py   Photos, a photo's page, thumbnails and face pictures
    ├── browse.py   Photos together, Calendar, Places, search
    ├── family.py   Family tree and relations
    ├── todo.py     To do, Strangers, Unsorted, Duplicate photos
    ├── settings.py Settings, Folders and scanning, Backups, Export
    ├── icons.py    the icons
    ├── langs.py    the languages; each one's text is a file in lang/ (zh.json, zh-TW.json, es.json …)
    └── static/     whoto.css, whoto.js and i18n.js (the pages' look and code)
```

Each part of `web/` has a `register(app, S)` function that adds its pages; `S` holds what `shared.py` made for them
(for example `S.db()` for the library and `S.page()` to wrap a page in the menu and header).

To add a language, copy `web/lang/es.json`, translate its texts (the notes at the top of `web/langs.py` say how)
and add its code to `ORDER` in `langs.py`; the tests check that nothing is missing. The README comes in the same languages
(`README.<code>.md`, linked at the top of each); the sections for developers (this one and Tests) are only in English.

The steps in [How it works](#how-it-works) map to `models.py` (steps 1–3), `scan.py` (running them on your photos) and
`grouping.py` (steps 4–5).

---

## Tests

Before changing the code, and again after, run the tests (about 20 seconds):

```bash
pip install -r requirements-dev.txt   # once
python -m pytest
```

They build small made-up libraries in a temporary folder, so your own library is never touched. They check grouping, the family rules,
security checks, backups, export, and that every page loads in every language. With [Node.js](https://nodejs.org) installed they
also check the JavaScript on every page.

---

## Credits and licences

- **Face models:** [InsightFace](https://github.com/deepinsight/insightface) `buffalo_l` (SCRFD and ArcFace), downloaded from InsightFace
  on first use. They are licensed for **non-commercial use only**, so Whoto is a free, personal tool. The Accurate finder is a build of
  SCRFD-34G hosted by the [Immich](https://immich.app) project.
- **Place names:** [GeoNames](https://www.geonames.org) (CC BY 4.0).
- **Maps:** © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, drawn with [Leaflet](https://leafletjs.com).
