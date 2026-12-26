[![English](https://img.shields.io/badge/English-blue)](README.md)
[![简体中文](https://img.shields.io/badge/%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-lightgrey)](README.zh-CN.md)
[![繁體中文](https://img.shields.io/badge/%E7%B9%81%E9%AB%94%E4%B8%AD%E6%96%87-lightgrey)](README.zh-TW.md)
[![Español](https://img.shields.io/badge/Espa%C3%B1ol-lightgrey)](README.es.md)
[![Français](https://img.shields.io/badge/Fran%C3%A7ais-lightgrey)](README.fr.md)
[![Deutsch](https://img.shields.io/badge/Deutsch-lightgrey)](README.de.md)
[![Português](https://img.shields.io/badge/Portugu%C3%AAs-lightgrey)](README.pt-BR.md)
[![日本語](https://img.shields.io/badge/%E6%97%A5%E6%9C%AC%E8%AA%9E-lightgrey)](README.ja.md)
[![한국어](https://img.shields.io/badge/%ED%95%9C%EA%B5%AD%EC%96%B4-lightgrey)](README.ko.md)

# 📸 Whoto

### Find the people in your memories.

A private, AI-powered photo organiser that runs entirely on your computer. No cloud, no account, no subscription. **Your photos stay yours.**

[![Download for Windows](https://img.shields.io/badge/%E2%AC%87%20%20Download%20for%20Windows-2ea44f?style=for-the-badge)](https://github.com/AladingKun/whoto/releases/latest/download/WhotoSetup.exe)

![A short tour: naming a face, a person through the years, a search, dragging photos into an album, comparing similar shots and the family](docs/images/tour.gif)

## ✨ Features

| | Feature | What it does |
|:---:|---|---|
| 👥 | **People** | Finds everyone in your photos. Name, merge or clean them up, and choose their picture |
| ✅ | **Review** | A list of what's left to sort, one button each. Naming the 25 biggest groups sorts most of a library |
| 🙋 | **Same person?** | Says yes, no or not sure to groups that look alike. Whoto only learns from what you say |
| 🎞️ | **Through the years** | Someone's best photo of every year, with who they were with and where |
| 🎁 | **Year in photos** | One year at a glance: the best photo of each month, who was there, who came back, where you went |
| ✨ | **Feels alive** | The page updates in place as you work, portraits grow into their page, and merging, confirming and undoing show what happened |
| 💬 | **Search with a sentence** | “Anna and Ben in Beijing in 2019”: names, places and dates, in several languages |
| 🌅 | **Search by what's in the photo** | “Beach at sunset”, “birthday cake”. An AI model on your computer looks at the pictures |
| 📅 | **Photos and Calendar** | Every photo by date, a calendar shaded by how many, and **On this day** |
| ⭐ | **Favourites and albums** | Star the photos you love and collect photos in albums. Smart albums fill themselves: “Anna, in Japan, in summer”. Nothing is copied or moved |
| 🔍 | **Clean up, side by side** | Compare similar shots at full size, zoomed together, and find photos that may be blurry. Favourites and photos in albums are never suggested |
| 🖼️ | **Six ways to look** | Squares, whole photos, masonry, a timeline by day, a contact sheet or one large photo at a time, in any size |
| ✏️ | **Edit dates, places and captions** | Fix a wrong camera clock for a whole trip at once, date old scans, add places. In Whoto, or written into the files so other apps see it too |
| 🗺️ | **Places** | A map of where your photos were taken, also without internet |
| 🤝 | **Photos together** | Photos that two or more people are all in, with their first and latest |
| 🌳 | **Family** | Set a few relations. Whoto draws the family tree and works out the rest |
| 🗑️ | **Trash** | Deleted photos wait there first. The files only go when you say so, into the Windows Recycle Bin |
| 🛟 | **Names are never lost** | A drive that's away, a moved or renamed folder: names stay, and come back with the photos |
| 💾 | **Backups and Undo** | A backup every day and before big steps. **Undo** for almost everything |
| 📤 | **Export** | A folder of photos for each person, or just a list |
| 🔒 | **Private** | Everything runs on your computer. Your photos are never uploaded or moved, only deleted when you empty the Trash yourself, and a file only changes when you ask for it |
| 🌍 | **Nine languages** | English, 简体中文, 繁體中文, Español, Français, Deutsch, Português, 日本語, 한국어. Light and dark |

| 🎞️ Through the years | 💬 Search | 🌳 Family |
|---|---|---|
| <img src="docs/images/years.jpg" width="250" alt="Through the years"> | <img src="docs/images/search.jpg" width="250" alt="Search"> | <img src="docs/images/family.jpg" width="250" alt="Family"> |
| **📚 Albums** | **🔍 Clean up** | **🖼️ Photos** |
| <img src="docs/images/albums.jpg" width="250" alt="Albums"> | <img src="docs/images/cleanup.jpg" width="250" alt="Clean up"> | <img src="docs/images/photos.jpg" width="250" alt="Photos"> |

<sub>The family in these pictures is invented and drawn.</sub>

## 🔒 Private by design

- **Everything runs on your computer.** Your photos, faces and names are never uploaded.
- **Your photos are never moved, and never deleted without you.** Whoto only reads them, unless you empty its Trash or choose to write a date, place or caption into the files.
- **What does use the internet:** downloading the AI models and a list of towns, once each, and the map pictures on Places. The map server sees which part of the map you look at,
  not your photos. **Settings → Map: Offline only** turns that off.

## 📖 Contents

- 🚀 [Quick start](#quick-start)
- 🧠 [How it works](#how-it-works)
- ⏱️ [Your first hour with Whoto](#your-first-hour-with-whoto)
- 🧭 [Guide to every page](#guide-to-every-page)
- ⚙️ [Settings for advanced users](#settings-for-advanced-users)
- 🔬 [Method, for researchers](#method)
- 🛠️ [Troubleshooting](#troubleshooting)
- 🗂️ [Where your data lives](#where-your-data-lives)
- 👩‍💻 [Code and tests, for developers](#code-and-tests)
- 📜 [Credits and licences](#credits-and-licences)
- 👤 [Author](#author)

---

<a id="quick-start"></a>
## 🚀 Quick start

**The easy way (Windows 10 and 11):** download **[WhotoSetup.exe](https://github.com/AladingKun/whoto/releases/latest/download/WhotoSetup.exe)** and run it. Whoto opens in its own window. If Windows says “Windows protected your PC”,
click **More info › Run anyway**: the file isn't signed. With an NVIDIA card, click **Download NVIDIA's files** once, in **Settings › Graphics card**, for much faster scans.

**From the source code** (it then opens in your browser):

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

Swap the `onnxruntime` package for one of these. Whoto picks the GPU on its own. **Settings › Graphics card** shows whether it works, and the exact command to run if it doesn't.

- **NVIDIA (Windows/Linux/WSL):** `pip uninstall onnxruntime && pip install "onnxruntime-gpu[cuda,cudnn]"`
  (the `[cuda,cudnn]` part installs the NVIDIA libraries it needs; without it Whoto falls back to the CPU)
- **Any GPU on Windows (AMD/Intel/NVIDIA):** `pip uninstall onnxruntime && pip install onnxruntime-directml`

**How fast is a scan?** About 2–5 photos a second on a laptop CPU, and over 100 a second on a modern NVIDIA GPU
(about 140 a second on an RTX 4070). Stop a scan any time (Ctrl+C or **Stop**); the next scan carries on where it left off.

</details>

---

<a id="how-it-works"></a>
## 🧠 How it works

Whoto does the same job as the "People" feature in phone photo apps, in five steps.
For the models, formulas and measurements, see [Method](#method).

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

### 👀 1. Find faces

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

### 📐 2. Straighten each face

People tilt their heads and stand at different distances. Using the 5 points, each face is turned, scaled and cropped to a
**112 × 112 pixel** picture with the eyes, nose and mouth always in the same place. Whoto also works out how far each face is
**turned to the side**; side-on faces are never picked as anyone's picture.

### 🔢 3. Turn each face into 512 numbers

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

### 🕸️ 4. Group look-alike faces into people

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

Someone in thousands of photos still comes out as several groups, so Whoto then compares **whole groups** and joins those that are clearly
the same person. Groups often seen side by side in photos are never joined: they're two people.

A group with **3 or more faces** becomes a person on the People page. Smaller groups, and faces that are **small (under 40 pixels)
or unclear (score under 0.65)**, go to **Individual faces**, where you can sort them by hand.

### 🎓 5. Update groups, learning from you

Grouping is never perfect, so Whoto learns from what you do. Naming a person, confirming faces, or answering **Same person?**
all feed into the next **Update groups** (on Review):

```mermaid
flowchart TD
    A["Faces you confirmed"] --> T["Each named person's trusted faces:<br/>confirmed ones, plus faces that came with<br/>the group and agree with their neighbours"]
    T --> M["Every other face is compared<br/>with all trusted faces"]
    M --> Q1{"Close to at least 2 trusted<br/>faces of one person (0.5+)?"}
    Q1 -- yes --> J["Joins that person"]
    Q1 -- no --> Q2{"Matches their confirmed faces<br/>from within 2 years? (0.45+)"}
    Q2 -- yes --> J
    Q2 -- no --> C["Grouped with the other leftovers<br/>(Chinese whispers, as in step 4)"]
    C --> N["3+ faces: a new unnamed group<br/>fewer: Individual faces"]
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

### 🔍 Searching for photos

A search like *Anna at the beach in 2019* is read in two steps:

1. **Names, places and dates** are picked out with simple rules, and only photos that fit them are kept.
2. **The rest** ("beach") goes to a second AI model, **SigLIP 2** by Google. It turns every photo, and your words, into 768 numbers, so that a photo of a
   beach and the word "beach" come out alike. The closest photos come first.

This model is optional: you turn it on in **Settings**. Like the face models, it runs on your computer. [More about it](#method-searching).

---

<a id="your-first-hour-with-whoto"></a>
## ⏱️ Your first hour with Whoto

1. **Scan your photos** (see [Quick start](#quick-start)).
2. **Open Review** at the top of the menu and start with what it suggests. Below it is everything else that's left:
   - **People to name:** start here. Name the biggest groups first: about 25 names, then **Update groups**, sort most of a library.
   - **Same person?** Is this group the same person as that one? Same, different, or not sure.
   - **Possible mistakes:** faces in your named people that Whoto is unsure about.
   - **Unfamiliar people** and **Individual faces** (optional).
   - **Update groups:** run it after a batch of changes. Named people pull the right faces towards them, so quality improves as you go.
3. **Made a mistake?** Press **↶ Undo** (or Ctrl+Z).

---

<a id="guide-to-every-page"></a>
## 🧭 Guide to every page

Click a section to open it.

<details>
<summary>👥 <b>People</b>: naming, merging and fixing groups</summary>

- **People** shows each group of faces Whoto thinks is one person. Click one and type a name.
  **Sort** by **Most photos**, **Name** or **Recently seen** (who's in your newest photos). Your choice is remembered.
- **Hover a card** for small buttons that work without reloading the page:
  - **★** (top left): make a named person a favourite. Favourites always come first.
  - **Fold a group:** click **★ Favourites**, **Named** or **Not named yet** to fold it or open it again. Whoto remembers it.
  - **Picture** (top right): choose the face shown for them.
  - **✎** (bottom right): type a name in place. An existing person's name merges the two (it asks first).
    **Enter** saves, **Esc** cancels.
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
- **Same person?** goes through everyone there's a question about, favourites and family first. Stop whenever you like: next time it carries on from there. For each group that might be them, choose **Same**, **Different** or **Not sure**, then **Apply**.
  Every group starts as **Not sure**, which changes nothing: Whoto only learns from what you say. Click a face to **look closer**, next to the person's own face from about the same time.
  You can stop at any point: where you are and your choices are still there later, also after closing Whoto. **⋯** has the quick ways, and **pairs** (two groups at a time).
- **Look-alikes** (a tab on a person's page): faces that look like them but aren't in their group. Handy for telling relatives apart.
  Pick the right ones and click **Yes**, or **Not *name*** so they aren't shown again.
- **Through the years** (a tab on a person's page): their best photo of every year, with who they were with and where. The row of faces at the top shows them growing up.
- **Same person split in two?** Give both groups the same name, or use **Merge into…**.
- **Individual faces:** faces seen fewer than 3 times, or small or blurry. Tabs: **Worth a look** (clear faces in photos with people
  you named, often relatives and friends), **Other clear faces**, **Small or unclear** and **All**.
  **Show by photo** gives one row per photo, with one **Delete** button for all its unsorted faces.
- **Unnamed people** (from Review), in four tabs: **Likely strangers**, **Unsure**, **Groups to name** (people you may know) and **All unnamed**.
  - **Whoto's guess** comes from the photos, not the face: how large the face gets, how crowded the photos are, how many people you named are in them, and on how many days.
    Every card says why, for example *Always small in the picture · In crowds* or *With Anna, Ben*. It only sorts the list. [How well it works](#method-strangers).
  - **Looks like Anna?** on a card: maybe the same person, split off. Press **Y** to merge them. These are never among the likely strangers.
  - **Filter by numbers:** type how many **photos** and **days**, from – to. Leave a box empty for no limit; the same number twice means exactly that many. Both have to fit.
  - **One key per group:** point at it (or use the arrow keys) and press **K** I know them (keep for naming), **N** Name…, **L** Later, or **D** Delete their faces… (for strangers; asks first). Click several to do them at once.
  - **Space** shows the whole photo with the face marked, when, where and with whom, and the photos taken around it. The same keys work there.
- **⋯ More** (on a person's page): **Merge into…**, **Break up group** (keep the faces, drop the group) and
  **Delete all faces…** (for a group of strangers; asks first).
- **A person can be in a photo more than once** (a collage, a mirror, a photo of a photo). Faces you put there yourself always stay.
  When Whoto sorts on its own, it only adds a second face that clearly looks like their other face in that photo.
- **Finding people:** wherever you type a name, suggestions appear as you type (part of a name is enough).
  **↑↓** and **Enter** pick one, or choose **＋ New person**. Press **/** to jump to the **Find a person** box.
- **Selecting:** on Review faces, Unsorted, Strangers and Look-alikes, the bar at the top shows what you can do once you select something.
  **Show N per page** shows more at once (for example 1,000 faces).
- **Undo** (**↶ Undo** or Ctrl+Z) takes back your last change, up to 50 steps. **Update groups** clears the history, because faces move around.
- **Keyboard keys** are shown on the buttons (for example Strangers **K/N/L/D**, Same person? **Y, N, U**); **?** lists them all while reviewing.

</details>

<details>
<summary>🖼️ <b>Photos, the viewer and a photo's page</b></summary>

- **Photos:** every photo in one long list, newest first (or **Oldest first**), grouped by month, with a line at the side to go to any date.
  More photos load as you scroll.
- **The viewer:** click any photo to see it full screen. It grows out of its place on the page, and goes back there when you close it.
  - **← →** (or swipe) for the previous or next photo, **N** shows or hides names on faces, **Esc** closes.
  - **F** makes it a favourite, **B** adds it to an album.
  - **Show in folder** (or **O**) opens the folder in File Explorer with the photo selected.
  - **Zoom:** mouse wheel or pinch to zoom where the pointer is, drag to move, double-click to zoom in and again (or **0**) to fit.
- **A photo's page** (**Details** in the viewer) has the photo and a panel beside it:
  - **People:** every face with its name, **Name…** for faces without one, **✓ Yes** for names Whoto guessed, **Not them?** to fix one.
  - **When**, **Where** (place and a small map), **Camera** (camera, lens, exposure, size) and **File** (folder).
  - Under the photo: photos from the **Same day** and **Nearby** (within 1 km).
- **Right-click a face box** to fix just that face: **Name this face…**, **✓ Yes, this is …**, **Remove from …** or **Delete this face**
  (for things that aren't faces; it doesn't come back on a rescan).
- **Select faces in a photo:** click face boxes (they turn blue), then **Delete the N selected faces**, or right-click for
  **Keep selected, delete the other N** (handy for your family in a crowd).
- **Delete all faces** (in the viewer): for photos of people you don't know. The photo stays. **Undo** brings them back.
- **Find more faces:** looks at one photo again more closely (small, far-away and close-up faces). Names are kept.
- **Add a face** (**A** in the viewer): drag a box around a face Whoto missed, then type who it is.
- **Photos without people:** on Photos, **People › No faces**, to check for missed ones.

</details>

<details>
<summary>🔍 <b>Photos, calendar, map and search</b></summary>

- **Select photos:** click the circle on a photo (or right-click › **Select**), then click more; **Shift**-click selects a range and **Ctrl+A** all that are shown. The bar at the bottom copies them to a folder. The selection stays while you look around.
- **Right-click a photo:** open it, show it in its folder, copy it, or see the photos from the same day.
- **What Whoto is doing** shows at the bottom right of every page, with the faces found so far. Click it for details.
- **Back** takes you to the same photo in a long list. With animations switched off in Windows, Whoto has none either.
- 🧭 **Grid · Calendar · Map**, at the top right of Photos, show the same photos three ways and keep what you filtered. Pick Anna, open the **Map** to see where she was, zoom in on Japan and click **Open these in Photos**, then the **Calendar** says when. **Calendar** and **Places** in the menu are shortcuts to these. A person's page has the same filter, for their photos.
- 🔎 **Filter Photos** with the chips above them: **People** (pick faces, or *only people without a name*, *no faces* …), **Places**, **Date** (a year, month, season or range, or photos with *only the file's date*) and **Filters** (caption, what's in the photo). Every choice says how many photos it would leave. An active chip shows what it's set to, and **×** clears it. The line stays while you scroll, with the month you're in. **ⓘ** by the title tells how many photos have no date and which files can't be opened, and why.
- ⭐ **Favourites:** the star on a photo, in the viewer (**F**) or on the selection bar. They're under Photos in the menu, and Clean up never suggests them.
- 📚 **Albums** collect photos without copying or moving a file. Add photos from the selection bar, by right-clicking, with **B** in the viewer, or with **Add photos** on the album. Pin one to the menu and you can drag photos onto it: one, or all that are selected. Dropped on **Albums** Whoto asks which album, and on **＋** it makes a new one. Choose the cover of an album with **⋯**. Deleting an album leaves its photos.
  - **Smart albums:** filter Photos by people, places, dates and more, then **Save as smart album…**. New photos that fit appear in it by themselves.
- 🧹 **Clean up** (Review › Clean up) finds photos you may not need: **the same photo twice** (identical files, smaller copies from chats, photos saved again), and your screenshots, receipts and memes. Whoto suggests which copy to keep, and you can change that. Files only count as identical when their whole contents are the same. Names, captions, dates and places move to the photo that stays, and everything goes to **Trash** first. Documents, cards and IDs are never suggested, except when the same file is there twice. In screenshots, receipts and memes, Whoto goes by what a picture looks like. Wrong? Right-click › **What is it?**
  - **Similar photos** shows several shots of the same moment next to each other, bursts too. You choose which to keep, one group at a time; Whoto never moves any of them on its own, and what you kept isn't asked about again. It compares how sharp the photos and their faces are, their light and who's in them, says which one it would keep and why, and points out photos that are much blurrier than the sharpest one. It compares photos taken within two minutes of each other, and needs searching by what's in a photo turned on.
  - **Compare side by side** shows one group at a time, two photos next to each other. Zoom and drag both together, or see them at **100%**. On the left is the photo Whoto recommends: **Set as reference** (**R**) puts the one on the right there instead, to compare the others with it, and **Swap sides** (**X**) changes the two around. **← →** picks the next one, **K** keeps it, **T** marks it for Trash, **F** makes it a favourite, **S** skips the group. Nothing moves until you click **Move … to Trash**, and Whoto remembers where you were.
  - **Possibly blurry** are photos without a similar one where even the sharpest parts are soft. **Look for blurry photos** checks every photo once. It's a guess, so nothing is marked for you; choose **They're fine** for the good ones. Dark photos, small ones and scans dated before 2000 aren't judged, and a shaken photo can be missed.
- 🖼️ **How photos are shown:** the button at the top right of every list of photos has **Squares**, **Whole photos** (rows, nothing cut off), **Masonry** (columns), **Timeline** (day by day, with the place), **Contact sheet** (very small, hundreds at once) and **Focus** (one large photo at a time, with date, place and names; arrow keys move). The slider, or **+** and **-**, changes the size. Whoto remembers your choice.
- 🕰️ **Go to any date:** the line at the right of a long list has a bar for every month, longer when it has more photos. Hold and drag along it, and the photos follow; just pointing at it shows the month and a few of its photos. Pull left while dragging to go day by day. **Esc** cancels.
- ✏️ **Edit when and where a photo was taken, and its caption:** **Edit** in the viewer (**E**) and on a photo's page, or for many at once from the selection bar or by right-clicking.
  - **When:** a date and time, only a month or year (*About 1998*, for scanned prints), or **Move by …** days, hours and minutes for a camera whose clock was wrong. You see before → after.
  - **Where:** search for a town, type coordinates, click the map, or take the place of a photo from the same day.
  - **Caption:** search finds it.
  - Whoto uses the change everywhere and keeps it when photos are scanned again. **Undo** and **Back to the original** take it back.
- 🗑️ **Delete photos, safely:** select photos (or open one) and press **Delete**, or right-click › **Move to Trash**. They're hidden from Whoto; **the files stay on your disk**. **Undo** or **Restore** brings them back with their names, and scans leave them there.
  - **Trash** (under Photos in the menu, when there's something in it) shows them all. **Delete from disk…** says what will happen, then moves the files to the Windows **Recycle Bin**. Nothing is ever deleted by itself.
  - **USB sticks and network drives have no Recycle Bin.** Whoto says so, and only deletes those for good if you tick the box.
  - After that Whoto has forgotten the photo, its names and faces too. If you take it back out of the Recycle Bin, the next scan reads it as a new photo.
- 💾 **Write into the photo files**, so Google Photos, Lightroom, your phone and other programs see it too: tick the box in the edit window, or use **Review › Write changes to files**.
  - It's done with [ExifTool](https://exiftool.org), downloaded once. Only these details change. Whoto compares the picture data before and after and keeps what it needs to make the file exactly what it was: **Back to the original**, then write once more.
  - JPEG, PNG, TIFF, HEIC and WebP. BMP files can't hold these details.
- 🔍 **A search becomes a filter:** type *Anna and Ben in Paris in 2022 at sunset* in the box at the top, and Photos opens with a chip for each part, to change or clear. The ✨ chip is what the photo shows: that's a best guess, so it puts the best matches first instead of leaving photos out. Sort those by **Best match**, **Newest** or **Oldest** (the last two, the calendar and the map use the 200 best). Seasons work too: *Anna in summer 2022*, *every winter* (winter 2022 is December 2022 to February 2023; if most of your photos are from south of the equator, the seasons are turned around).
- 🔍 When nothing fits, Whoto offers the search without one of its parts, with how many photos that finds; **×** on a part leaves it out.
- **Calendar:** your photos by date, in four levels (**Calendar › 2018 › September › 2 September**).
  - **Calendar:** **On this day** (today's date in earlier years), then a card for every year.
  - **A year:** twelve small months, each day shaded by how many photos (darker is more).
  - **Year in photos** (a button on a year): the best photo of each month, who is in the most photos and who is most often together, **First photos with** and **Back again** (not in any photo for 3 years or more), places, and the busiest month and day. Only people you named count. Someone you'd rather not see there: **×** on their card, or **More › Leave out of Year in photos** on their page. No photo with them is picked either, and **Left out** at the bottom brings them back.
  - **A month:** a big calendar with a photo from each day.
  - **A day:** click it to see its photos in the grid, with the days before and after it and the same day in other years.
  - **‹ ›** or **← →** go to the year, month or day before and after.
  - Filter it like the grid: pick a person to see the days they're in photos, or several for the days they're **all** in. The month or year you open becomes the **Date** chip.
  - Photos without a date aren't on the calendar; the page says how many.
- **Places:** a map of where your photos were taken, from the location phones save in each photo.
  - Photos are grouped into bubbles; click one to zoom in. The photos in view are listed under the map.
  - It shows the photos of the filter, and says how many of them have no location. **Open these in Photos** keeps the part of the map you're looking at as a filter (**This area**).
  - Place names are worked out on your computer from a list of the world's towns (GeoNames, downloaded once, 3.5 MB).
  - The map pictures come from OpenStreetMap: it sees which part of the map you look at, not your photos or their locations.
    **Without internet** Whoto draws a plainer map itself. **Settings → Map: Offline only** always uses it.
- **Photos together:** pick two or more people (up to 5) under **People**. **Just them** shows only photos with no one else in them. It also says when their first and latest photos together were.
- **The search box at the top** finds people, dates and places: a year (`2015`), a month (`March 2015`, `2015-03`, `2015年3月`),
  a day (`2015-03-09`), or part of a place's name (`beij`).
- **Search with a sentence:** type it in the same box and press **Enter**, for example `Anna and Ben in Beijing in 2019` or `张三2015年以后在北京的照片`.
  - It finds the **names** you gave, **places** (also by their names in other languages: 北京, Pékin) and **dates**: a year, month or day, `2015-2019`,
    `before 2015`, `since 2015`, `last year`, `in March`. **Only** or **just** leaves out photos with anyone else. All of it has to fit.
  - Only photos with a location can be found by place.
- **Search by what's in the photo:** `beach at sunset`, `birthday cake`, or together with the rest: `Anna on a bike in 2019`. The photos that fit best come first.
  - Turn it on once, when a search offers it or in **Settings**. It downloads a model (about 500 MB with a graphics card, 410 MB without), then looks
    at every photo in the background. **Stop** keeps what's done. New photos are added after each scan.
  - It needs the `tokenizers` package: if you installed Whoto before this feature, run `pip install -r requirements.txt` again in the Whoto folder.

</details>

<details>
<summary>🌳 <b>Family</b>: relations and the family tree</summary>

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
<summary>📁 <b>Folders and scanning</b></summary>

- **Settings → Folders and scanning** lists the folders Whoto looks in, with how many photos and faces each has.
  - **Add a folder** and it's scanned right away. **Scan for new photos** finds new, changed and moved photos.
  - Scans run in the background with a progress bar; **Stop** keeps what's done. Groups are updated afterwards.
  - **Something can't be read?** Photos in a folder Whoto can't read stay in the library with their names, and so does a changed
    photo it can't open (half copied, or locked). The next scan tries again. The black window lists what couldn't be read.
  - **Names are never lost because a file isn't there.** A photo whose file is gone is only hidden, and its faces and names are kept (its faces still
    help to recognise people). When the file is back, so is the photo. **Missing photos** lists them, and only you can remove them for good.
  - **Moved or renamed a folder inside your library?** The next scan recognises the photos by name, size and date, and their names come along.
  - **⋯ → The folder moved…** is for a whole folder in another place, or a drive with another letter. Whoto checks that the photos are there first.
  - **⋯ → Take out of Whoto…** removes a folder's photos and faces from the library (asks first and saves a backup; files aren't touched).
- **Face finder** (on Settings; scans from the terminal use it too):
  - **Standard** (SCRFD-10G): the fastest.
  - **Accurate** (SCRFD-34G): about half as fast, finds about 6% more faces (sideways and upside-down ones, small ones in the background).
    Downloads 39 MB once.
- **Full rescan…** (on Folders): reads every photo again with the chosen finder (about 35 minutes for 80,000 photos with Accurate).
  Faces of named people and faces you confirmed are kept exactly as they are.
- Scans decode big JPEGs at half size (at least 1,400 pixels), about 15% faster with the same faces found.

</details>

<details>
<summary>💾 <b>Export and Backups</b></summary>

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
<summary>⚙️ <b>Settings</b></summary>

- **Language:** English, 简体中文 (Simplified Chinese), 繁體中文 (Traditional Chinese), Español, Français, Deutsch, Português, 日本語 or 한국어.
- **Appearance:** Light, Dark, or Same as system.
- **Face finder:** Standard or Accurate (see Folders and scanning).
- **Graphics card:** shows what Whoto runs on, and if that isn't your graphics card, why and what to do. **Automatic** uses the card if it works, otherwise the processor; **Processor only** never uses it. If the card stops working during a scan, the processor carries on and no photo is skipped.
- **Map:** Online (OpenStreetMap pictures) or Offline only (nothing goes over the internet).
- **Backups:** how often (every day, every week, or only before big steps) and how many to keep (1, 2, 3, 5 or 10).

</details>

---

<a id="settings-for-advanced-users"></a>
## ⚙️ Settings for advanced users

The grouping settings, from the terminal:

| Setting | Default | What it does |
|---|---|---|
| `--threshold` | 0.50 | How similar two faces must be to count as one person. Higher: fewer mix-ups, more split groups. |
| `--min-faces` | 3 | How many faces a group needs to show on People. |
| `--det-size` (scan) | 640 | The size photos are shrunk to for finding faces. Bigger finds smaller faces in group shots, but is slower. Any size but 640 uses the Standard face finder, also if you chose Accurate. |

```bash
python -m whoto cluster --threshold 0.55        # stricter
python -m whoto cluster --min-faces 2           # also make groups for people seen twice
python -m whoto scan "D:\Photos" --det-size 960
python -m whoto stats
```

Start with the defaults. Name your main people first, then update groups.

---

<a id="method"></a>
## 🔬 Method, for researchers

*For developers and researchers: the technical version of [How it works](#how-it-works).*

### 🗺️ Overview

Whoto treats sorting a photo library by person as **semi-supervised, open-set identity clustering**. The number of people isn't
known, most faces have no label, and the labels come from the user a few at a time. Two pretrained networks turn photos into face
embeddings. Everything after that works on the embeddings, without training: matching against the user's labelled faces, then graph
clustering of the rest.

```mermaid
flowchart LR
    I["Photo"] --> D["Detector<br/>SCRFD (frozen)"]
    D --> A["Alignment<br/>5 points, 112 × 112"]
    A --> E["Encoder<br/>ArcFace R50 (frozen)"]
    E --> Z[("512-d unit<br/>embeddings")]
    Z --> S["1. Match to named people<br/>(supervised, nearest neighbours)"]
    S -- "not matched" --> C["2. Chinese whispers<br/>(unsupervised)"]
    S --> P["People"]
    C --> P
    P -- "name, confirm, reject" --> L["User labels"]
    L --> S
```

| Part | Model or algorithm | Learned? |
|---|---|---|
| Face detection | SCRFD-10G [1], or SCRFD-34G (Accurate) | Pretrained, frozen |
| Alignment | Least-squares similarity transform to the ArcFace template | No |
| Face encoder | ArcFace [2], ResNet-50 trained on WebFace600K [3] | Pretrained, frozen |
| Named people | Nearest neighbours among trusted faces | No training: the user's labels are the reference set |
| Unnamed people | Chinese whispers [4] on a nearest-neighbour graph | No, unsupervised |

**The networks are never fine-tuned.** Confirming a face changes the reference set, not a weight, so its effect can be traced and
undone, and no photo or label is needed to train anything.

<details>
<summary>👀 <b>Detection and alignment</b></summary>

A photo is decoded to at most 2048 pixels and seen twice: at 640 × 640, and at 320 × 320 with a 25% black border. The second look finds
faces too large for the first. Detections scoring at least 0.5 are kept, with non-maximum suppression at IoU 0.4, and faces under
20 pixels are dropped. The five landmarks (eyes, nose, corners of the mouth) give the similarity transform to a 112 × 112 crop.

</details>

<details>
<summary>🔢 <b>Embedding</b></summary>

The encoder *f* maps an aligned crop *x* to a unit vector, so the similarity of two faces is the cosine of the angle between them:

```math
z_i = \frac{f(x_i)}{\lVert f(x_i) \rVert_2} \in \mathbb{R}^{512}, \qquad s_{ij} = z_i^\top z_j
```

One threshold, τ = 0.5 (`--threshold`), sets the scale for every decision below. Neighbour searches are exact, not approximate.

</details>

<details>
<summary>🎯 <b>Step 1: matching to named people</b></summary>

Each named person *p* has a set of **trusted faces** *T<sub>p</sub>*. It holds the faces the user confirmed, and faces that came with the
group when it was named and whose mean similarity to their 5 nearest such faces in the group is at least τ. Two kinds of face are kept out:

- **Faces Whoto assigned itself.** They would be pseudo-labels, and trusting them would let one mistake recruit more (confirmation bias).
- **Faces with a detection score under 0.75**, unless the person has nothing clearer. Blurred faces and the backs of heads resemble each
  other whoever they are.

Faces the user confirmed never move. Any other face *i* is compared with all trusted faces. With *p* the person of its nearest
trusted face, and *s*₁ ≥ *s*₂ its two highest similarities, it is accepted when

```math
s_1 \ge \tau \quad\text{and}\quad \big[\, (s_2 \ge \tau - 0.05 \ \text{and both are faces of } p) \ \ \text{or}\ \ s_1 \ge \tau + 0.1 \ \ \text{or}\ \ |T_p| = 1 \,\big]
```

Constraints on top of this rule:

- **Cannot-link, from the user:** a face taken out of a person is never matched to them again.
- **Cannot-link, from the photo (soft):** a second face of the same person in one photo needs a similarity of τ + 0.08 to the first.
- **Hysteresis:** a face that came with a named group moves to another person only if it fits there at least 0.05 better. Faces Whoto
  assigned itself get no such protection: they are matched from scratch at every update.
- **Group check:** the faces about to join are first clustered as in Step 2. A group joins *p* only if its median best similarity to *p* is at
  least τ + 0.10. Otherwise it stays a group of its own, and **Same person?** asks. Single faces of two siblings often pass τ; a whole group of
  one person's faces passes it by far.
- **Ageing:** similarity falls as the years between two photos grow. A clear face that misses the rule can still join *p* if its mean
  similarity to their 2 closest confirmed faces from within 2 years is at least 0.45, and 0.1 above its best match with anyone else.
- **Hard faces:** an unclear, side-on or small face can join from 0.42 (the mean similarity to their 2 closest confirmed faces), if that is
  0.15 above its best match with anyone else.

</details>

<details>
<summary>🕸️ <b>Step 2: clustering the rest</b></summary>

The remaining faces with a detection score of at least 0.65 and a size of at least 40 pixels form a graph. Each is linked to its 20
nearest neighbours where *s<sub>ij</sub>* ≥ τ, and the similarity is the weight of the link. Every face starts with its own label, then takes
the label with the most weight around it:

```math
\ell_i \leftarrow \arg\max_{\ell} \sum_{j \in \mathcal{N}(i)} s_{ij}\, \mathbf{1}[\ell_j = \ell]
```

This repeats until nothing changes, or for 30 rounds. The number of clusters is never set. Chinese whispers normally visits nodes in random
order; here the order comes from the face ids, so results are repeatable and a few new faces don't reshuffle the other groups.
Clusters of 3 or more faces become people, and the rest stay unsorted.

**Joining clusters.** Each face only sees its 20 nearest neighbours, and for someone in thousands of photos those are near-copies of the same
moment. So Chinese whispers alone splits people with many photos into many clusters. A second pass compares whole clusters with *S(A, B)*, the measure
defined in the next part, and joins two when it is at least τ + 0.10. Each round joins a cluster with at most one other, likeliest first, and
compares the joined ones again, until nothing changes. Two clusters that share more than 5% of the smaller one's photos are never joined.

</details>

<details>
<summary>🙋 <b>Asking the user</b></summary>

**Same person?** picks the pairs of groups worth a question. Two groups *A* and *B* (up to 60 of the clearest faces each) are compared by
their median best match, which a few wrong faces in either group hardly affect:

```math
S(A,B) = \tfrac{1}{2}\Big( \underset{a \in A}{\mathrm{median}} \max_{b \in B} s_{ab} + \underset{b \in B}{\mathrm{median}} \max_{a \in A} s_{ab} \Big)
```

A pair is asked about from τ − 0.10, or τ − 0.15 if one of them has a name. Groups often seen in the same photo are left out: they are two people.
Each answer becomes a merge or a cannot-link constraint.

</details>

<a id="method-strangers"></a>
<details>
<summary>🙈 <b>Strangers</b></summary>

Which unnamed groups are strangers? A face doesn't say; the photos around it do (`strangers.py`). Each group gets a score, the sum of:

| Clue | Weight | Learned? |
|---|---|---|
| log₂ of the largest the face gets (its side, as a share of the picture's) | +1.1 | From the author's library |
| log₂ of how many faces their photos have, on average (deleted ones included) | −1.5 | From the author's library |
| log₂ of 1 + how many different people with a name are in those photos | +2.2 | From the author's library |
| log₂ of on how many days they were seen | +0.5 | Set by hand |

Below −2 a group is a *likely stranger*, above 1 it's one *to name*, between them *unsure*. With fewer than 10 names, the third clue is left out and the others weigh differently.
A group whose average face is close to a named person's (cosine 0.45 or more) is asked about ("Looks like Anna?") and never counts as a stranger.

**How well it works.** The test: 699 groups made of 14,553 faces the author had deleted as strangers, against 124 named people, each cut down to what a single meeting leaves
(one day's photos, 3 or more):

| | Strangers found | Friends met once, wrongly listed as strangers |
|---|---|---|
| Before: 10 photos or fewer, or one day only | 94% | 100% |
| Now | 71% | 2% |

A friend scores above a stranger 96% of the time (AUC; the library in five parts, each scored with weights learned from the other four). With the first two clues alone it's 89%; photo counts alone give 77%. Sharpness, the place in the picture,
being the largest face and being alone in a photo were tried too and added nothing. One library, one person's choices: in others the numbers will differ.

</details>

<a id="method-searching"></a>

<details>
<summary>🔍 <b>Searching</b></summary>

| Part of the search | How it's found | Learned? |
|---|---|---|
| Names, places, dates | Rules (`search.py`): names in the library, GeoNames spellings, date patterns | No |
| What the photo shows | **SigLIP 2** [5], `siglip2-base-patch16-224` (`look.py`) | Pretrained, frozen |

```mermaid
flowchart LR
    Q["Anna at the beach in 2019"] --> R["Rules"]
    R -- "Anna, 2019" --> F["Filter the photos"]
    R -- "beach" --> T["Text encoder<br/>SigLIP 2 (frozen)"]
    P["Every photo, once,<br/>in the background"] --> V["Image encoder<br/>SigLIP 2 (frozen)"]
    V --> D[("library.look.db<br/>768 numbers a photo")]
    D --> C["Rank by cosine<br/>similarity"]
    T --> C
    F --> C
    C --> O["Best photos first"]
```

**Rules first.** Names, places and dates filter the photos exactly; no model is involved.

**Then the model, for what's left.** SigLIP 2 works like CLIP: an image encoder *g* and a text encoder *h*, trained together on pictures and their captions, put both in
one space of 768 dimensions. It was trained on many languages, so a search needn't be in English. A photo *I* and a text *q* are compared by cosine similarity:

```math
\mathrm{score}(I, q) = \frac{g(I)^\top h(q)}{\lVert g(I) \rVert_2 \, \lVert h(q) \rVert_2}
```

- **Photos** are scaled to 224 × 224 pixels and encoded once, in the background. Their vectors are kept in `library.look.db`, so a search only encodes its own text.
- **Text** is put in small letters and cut to 64 tokens. English text is written as "this is a photo of …", like the captions the model knows.
- **Versions:** the image encoder runs in 16-bit on a graphics card, or in 8-bit on the processor. The text encoder always runs in 8-bit on the processor.
- **Check:** before its first use, the model has to match four plain colours with their names. If a graphics card fails that, the processor is used.

There is no threshold: the score orders the photos, it doesn't decide which ones fit. With no beach in the library, the closest photos still come up. The quality of
this ranking hasn't been measured yet.

**What kind of picture it is** (`kinds.py`, for Clean up) comes from the same vectors. Each photo is compared with short descriptions of documents, receipts, cards, screenshots, whiteboards
and memes, and with descriptions of ordinary photos. It only gets one of those kinds when the best of the first is at least 0.02 closer than the best of the second;
the kind is then the one whose two best descriptions fit best on average. The margin was set on a small set of made-up pages, cards and screens, not on labelled photos,
so how often it's right in a real library hasn't been measured. A file named "Screenshot…" always counts as one, and what you say yourself counts more than any guess.

</details>

<details>
<summary>📏 <b>What was measured</b></summary>

These are the experiments behind the design choices, on the author's own library (about 77,000 photos and 169,000 faces, some 35,000 of
them confirmed by hand):

| Question | Test | Result |
|---|---|---|
| Should unclear faces recognise others? | 36,573 confirmed faces | They were 5% of the faces and 75% of the mix-ups |
| Does leaving them out help? | Forget 15% of the confirmed faces, group again | Faces put with the wrong person: 13 → 0 |
| Should side-on faces be left out too? | The same test | No: side-on faces left unplaced rose from 2.6% to 6.5%, with no gain |
| Does the ageing rule help? | Forget one whole year of each person's confirmed faces | 6 of the 81 faces the usual rule missed were placed, none wrongly |
| Is the bordered second look needed? | Crops where a face fills 75% of the photo | Found 13% of the time without it, 100% with it |
| SCRFD-34G or 10G? | 597 photos | 34G found 6% more faces; both found 99.7% of the confirmed ones |

</details>

<details open>
<summary>📊 <b>Evaluation</b></summary>

`python -m whoto evaluate` measures the grouping on any library with confirmed faces. It takes the names of some confirmed faces away,
updates the groups, and counts how many come back. It works on a temporary copy without names, file paths or pictures, and only reads the library.

| Test | What loses its name |
|---|---|
| `random` | 15% of each person's confirmed faces. The easiest: photos taken seconds apart may keep theirs |
| `day` | Every face of a person from 15% of the days they were photographed |
| `year` | Every face of a person from one whole year |
| `unknown` | Whole people, a third of them at a time: do their faces stay out of the other named people? |
| `fresh` | Everyone: clustering alone, scored with BCubed precision and recall |
| `effort` | Everyone, and then the biggest groups are named one by one |

Results on the author's library, for the 33 people with 10 or more confirmed faces (`fresh` scores all 35,399 confirmed faces):

| Test | Seeds | Faces | Right person | Wrong person | Unplaced | Right, average per person |
|---|---|---|---|---|---|---|
| `day` | 0 | 5,165 | 98.37% | 0.02% | 1.61% | 80% |
| `year` | 0, 1 | 4,197 | 92.97% | 0.02% | 7.01% | 75% |
| `unknown` | 0, 1, 2 | 35,176 | - | 1.19% | 98.81% | - |

- **Once everyone has a name, mistakes are rare.** Faces left out are the usual failure: in `year`, 25% of unclear faces and 14% of
  side-on faces weren't placed, against 5% of clear ones facing the camera.
- **Relatives who look alike are kept apart.** Two of the people with the most photos look so alike that a typical face of one scores
  0.55 against the other, above the bar. Before faces were checked as a group (Step 1), naming only one of them pulled in many
  of the other's faces, and `unknown` gave 27% wrong. The price is in `year`: 2% more of the faces wait for an answer to **Same person?**.
- **People with few confirmed faces do worse.** Three people have 80% of the confirmed faces, so the average per person is well below the total.
- **Joining clusters matters most when nobody has a name yet.** It nearly quadruples the recall of `fresh`, and precision stays the same:

  | `fresh` | Precision | Recall | F1 | Groups per person (median, most) |
  |---|---|---|---|---|
  | Chinese whispers alone | 99.74% | 22.33% | 36.49% | 4, 84 |
  | With clusters joined | 99.75% | 82.47% | 90.29% | 2, 23 |

  The margin of 0.10 was chosen on this same library.

**How much work is it to sort a library?** `effort` starts without any names. A simulated user who knows everyone names the biggest unnamed group, again and again, and
the groups are updated after every 25. A group of strangers costs an answer too. On the author's library:

| Answers | Confirmed faces under the right name | Strangers among the answers |
|---|---|---|
| 10 | 77% | 0 |
| 25 | 91% | 0 |
| 50 | 94% | 3 |
| 75 | 96% | 14 |
| 100 | 97% | 26 |

- Three people have 80% of these faces, which is why the first answers do so much.
- **Order matters.** Answering 25 **Same person?** questions first, about groups without a name, put no face under a name. So Review starts with naming the biggest groups
  while fewer than 20 people have a name.

**Tried and left out: a margin for every match.** A face would only join its best person if the second best is clearly further away. On confirmed faces with their year
hidden, a margin of 0.05 stopped 23 wrong faces, but also about 140 right ones. A margin of 0.10 stopped 34, and about 800 right ones. The rules that use a margin (ageing and hard faces) keep it.

To compare two versions of the code, or two thresholds, run both with the same `--seed`: the same faces are hidden.

```bash
python -m whoto evaluate                                    # every test, 3 runs each (about 25 minutes on a CPU)
python -m whoto evaluate --tests year --threshold 0.45      # try another threshold
python -m whoto evaluate --names --json results.json        # who was mixed up with whom; save the numbers
```

</details>

<details>
<summary>⚠️ <b>Limits</b></summary>

- **One private library.** The numbers come from one person's photos, and the design choices were made on the same library. They aren't a
  benchmark, the data can't be shared, and other libraries may behave differently.
- **Labels made with the tool.** Faces were confirmed in Whoto, where its own grouping is what the user sees first. That can make results look
  better than they are.
- **Inherited bias.** Face recognition models can be less accurate for some groups of people, such as children. This hasn't been
  measured here.
- **Fixed encoder.** It can't learn what sets two similar relatives apart. A small layer trained on the confirmed faces is a possible next
  step. It isn't built, and would have to beat the current method on people and years it wasn't trained on.

</details>

<details>
<summary>📚 <b>References</b></summary>

1. J. Guo, J. Deng, A. Lattas, S. Zafeiriou. *Sample and Computation Redistribution for Efficient Face Detection.* 2021. [arXiv:2105.04714](https://arxiv.org/abs/2105.04714)
2. J. Deng, J. Guo, J. Yang, N. Xue, I. Kotsia, S. Zafeiriou. *ArcFace: Additive Angular Margin Loss for Deep Face Recognition.* 2018. [arXiv:1801.07698](https://arxiv.org/abs/1801.07698)
3. Z. Zhu et al. *WebFace260M: A Benchmark Unveiling the Power of Million-Scale Deep Face Recognition.* 2021. [arXiv:2103.04098](https://arxiv.org/abs/2103.04098)
4. C. Biemann. *Chinese Whispers: an Efficient Graph Clustering Algorithm and its Application to Natural Language Processing Problems.* TextGraphs, 2006. [ACL Anthology W06-3812](https://aclanthology.org/W06-3812/)

5. M. Tschannen et al. *SigLIP 2: Multilingual Vision-Language Encoders with Improved Semantic Understanding, Localization, and Dense Features.* 2025. [arXiv:2502.14786](https://arxiv.org/abs/2502.14786)

</details>

---

<a id="troubleshooting"></a>
## 🛠️ Troubleshooting

- **The page doesn't open:** Whoto isn't running. Start it again, and look in the black window for the address: if another program uses port 8765, Whoto takes the next free one.
  To choose one yourself: `python -m whoto serve --port 9000`.
- **"Couldn't read … folders or files"** in the black window: a drive dropped out, or Whoto isn't allowed to open them. Their photos
  stay in the library. Reconnect the drive and scan again.
- **Photos disappeared after a scan:** their files weren't there, for example because a drive wasn't connected. Nothing is lost: see
  **Folders → Missing photos**. Connect the drive and scan again, and they come back with their names.
- **The drive has another letter, or a folder moved:** on **Folders**, use **⋯ → The folder moved…**.
- **Something looks wrong after a change:** **↶ Undo** (Ctrl+Z) takes back the last steps. For bigger problems, restore a backup.
- **"Couldn't open the folder: Exec format error"** (Show in folder, in WSL): WSL can't start Windows programs when systemd is on.
  Fix it once in a WSL terminal: `echo ':WSLInterop:M::MZ::/init:PF' | sudo tee /usr/lib/binfmt.d/WSLInterop.conf`,
  then run `wsl --shutdown` in Windows PowerShell and start Whoto again.

---

<a id="where-your-data-lives"></a>
## 🗂️ Where your data lives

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

Use `--db path\to\other.db` to keep separate libraries. Your photos are never moved or uploaded, and only modified when you write details into them.
The only things Whoto fetches from the internet are the face models and the list of towns (once each), the search model if you turn on searching
by what's in the photo (once), and the map pictures on Places.

---

<a id="code-and-tests"></a>
## 👩‍💻 Code and tests, for developers

### 🏗️ How the code is organised

Whoto is a Python package, `whoto/`, started with `python -m whoto`. Each file is one part of the job:

```
whoto/
├── __main__.py     python -m whoto (runs cli.py)
├── cli.py          the commands: scan, serve, export, backup, cluster, reset, stats, evaluate
├── common.py       settings and paths every part shares
├── models.py       the face models: finder (SCRFD) and reader (ArcFace)
├── device.py       the graphics card: does it work, and what to do if not
├── nvidia.py       NVIDIA's files, downloaded once
├── desktop.py      Whoto in its own window (the installed app)
├── images.py       opening photos, small face pictures
├── db.py           the library database (library.db)
├── paths.py        photo folders, Windows / WSL paths, choosing a folder
├── scan.py         scanning folders for new and changed photos
├── grouping.py     grouping faces into people (Chinese whispers, Update groups)
├── family.py       relations between people
├── albums.py       favourites, albums and smart albums
├── copies.py       finding the same photo twice, for Clean up
├── moments.py      several shots of the same moment, for Clean up
├── quality.py      which of them is best: sharpness, faces, light; and which photos may be blurry
├── upgrade.py      numbered steps that bring an older library up to date
├── backups.py      backups of the library
├── export.py       a folder per person
├── places.py       where photos were taken
├── recycle.py      putting files into the Recycle Bin
├── metadata.py     dates, places and captions you change, and writing them into the files
├── exiftool.py     getting and running ExifTool
├── stats.py        library statistics
├── evaluate.py     testing how well grouping works, on confirmed faces
├── strangers.py    which unnamed groups are likely strangers
├── search.py       understanding a search: names, places and dates in a sentence
├── look.py         searching by what a photo shows (SigLIP 2)
├── kinds.py        photo, document, receipt, screenshot …, from the same numbers
└── web/            the pages in the browser
    ├── app.py      makes the web app and adds each part below
    ├── shared.py   what the pages share: library connection, page layout, photo grids, background jobs
    ├── security.py only this computer's own Whoto pages may talk to Whoto
    ├── people.py   People, a person's page, Review faces
    ├── review.py   Same person?
    ├── actions.py  the buttons: name, merge, confirm, move or delete faces, Undo
    ├── photos.py   Photos, a photo's page, thumbnails and face pictures
    ├── filters.py  the filter of Photos, which the list, calendar, map, search and people's pages share
    ├── albums.py   favourites, albums and smart albums
    ├── browse.py   the calendar, the map and the search box
    ├── find.py     searching with a sentence, and by what a photo shows
    ├── meta.py     changing dates, places and captions
    ├── cleanup.py  Clean up: copies, screenshots, receipts and memes
    ├── kind.py     what kind of picture it is, and correcting it
    ├── gallery.py  how a list of photos is shown: squares, whole, masonry, timeline, contact sheet, focus
    ├── family.py   Family tree and relations
    ├── life.py     someone through the years
    ├── year.py     Year in photos
    ├── missing.py  Missing photos, folders that moved
    ├── trash.py    Trash: photos waiting to be deleted
    ├── todo.py     Review, Unnamed people, Unsorted
    ├── settings.py Settings, Folders and scanning, Backups, Export
    ├── about.py    About Whoto
    ├── icons.py    the icons
    ├── langs.py    the languages; each one's text is a file in lang/ (zh.json, zh-TW.json, es.json …)
    ├── jobs.py     what runs in the background, for the button on every page
    └── static/     whoto.css, i18n.js, and js/: the pages' script, one file per topic (put together in shared.py)
```

Each part of `web/` has a `register(app, S)` function that adds its pages; `S` holds what `shared.py` made for them
(for example `S.db()` for the library and `S.page()` to wrap a page in the menu and header).

### How the languages work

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
(`README.<code>.md`, linked at the top of each); this part is only in English.

The steps in [How it works](#how-it-works) map to `models.py` (steps 1–3), `scan.py` (running them on your photos) and
`grouping.py` (steps 4–5).

### 🧪 Tests

Before changing the code, and again after, run the tests (about 20 seconds):

```bash
pip install -r requirements-dev.txt   # once
python -m pytest
```

They build small made-up libraries in a temporary folder, so your own library is never touched. They check scanning, missing and moved photos, grouping, searching, `evaluate`, the family rules,
security checks, backups, export, and that every page loads in every language. With [Node.js](https://nodejs.org) installed they
also check the JavaScript on every page.

<details>
<summary>📦 <b>The Windows installer</b></summary>

`WhotoSetup.exe` is this same code, packed with Python and every package, so nobody needs a terminal. GitHub builds it on a Windows
computer, installs it there and tries it (`.github/workflows/installer.yml`):

- **To try a build:** on GitHub, **Actions › Installer › Run workflow**. The file is under **Artifacts** when it's done. A push that changes `installer/` does the same.
- **On your own computer:** double-click `installer\build.bat` (it needs Inno Setup: `winget install JRSoftware.InnoSetup`). It makes `dist\WhotoSetup.exe`.
- **To publish one:** set `VERSION` in `whoto/common.py`, commit, then `git tag v1.0.0` and `git push origin main v1.0.0`. The installer is added to a new release.

From this source folder Whoto stays in the browser (`Start Whoto.bat`). For the window: `pip install pywebview`, then `python -m whoto app`.

What's different in the installed app (`whoto/desktop.py`):

- **Data** is in `%LOCALAPPDATA%\Whoto`, not in the program's folder, so updating keeps it. What goes wrong is written to `whoto.log` there.
- **Uninstalling** removes the program and what can be downloaded or made again (models, NVIDIA's files, ExifTool, thumbnails). It asks before deleting the library
  (names, faces, backups), and keeps it unless you say yes. Photos are never touched.
- **Its own window,** like any other app, instead of the browser: the same pages, shown with Microsoft's WebView2 (part of Windows 11 and of nearly every Windows 10).
  **←**, Alt+← and F5 work as in a browser, and links to other sites open in the browser. Closing the window quits Whoto; during a scan it asks first.
  Opening Whoto twice brings up the window that's there. Without WebView2, Whoto opens in the browser, with an icon next to the clock to quit.
- **NVIDIA cards:** it comes with the CUDA 13 version of `onnxruntime`, which also runs on the processor. NVIDIA's own files (844 MB) aren't in the installer:
  Whoto downloads them once, when you click the button on the Welcome page or in **Settings › Graphics card** (`whoto/nvidia.py`, each file checked by its SHA-256).
  This needs an NVIDIA driver 580 or newer, and doesn't work with the GTX 10 series or older: those use the processor.

`installer/whoto.spec` packs the app (PyInstaller), `installer/whoto.iss` makes the setup file (Inno Setup), and `Whoto.exe --self-test FILE` checks that nothing is missing.

</details>

---

<a id="credits-and-licences"></a>
## 📜 Credits and licences

- **Face models:** [InsightFace](https://github.com/deepinsight/insightface) `buffalo_l` (SCRFD and ArcFace), downloaded from InsightFace
  on first use. They are licensed for **non-commercial use only**, so Whoto is a free, personal tool. The Accurate finder is a build of
  SCRFD-34G hosted by the [Immich](https://immich.app) project.
- **Search model:** [SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-224) by Google (Apache 2.0), in the ONNX version by the
  [ONNX Community](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX), downloaded if you turn on searching by what's in the photo.
- **Place names:** [GeoNames](https://www.geonames.org) (CC BY 4.0).
- **Writing into photo files:** [ExifTool](https://exiftool.org) by Phil Harvey (Artistic License or GPL), downloaded when you first write into a file.
- **Maps:** © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, drawn with [Leaflet](https://leafletjs.com).

---

<a id="author"></a>
## 👤 Author

Whoto is made by **Alading Kun**.

- 🌐 [aladingkun.com](https://aladingkun.com)
- 💻 [github.com/AladingKun](https://github.com/AladingKun)
