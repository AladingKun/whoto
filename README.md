# Whoto

**Who's in your photos, found by private AI.**

Groups your photo library by the people in it, like the iCloud / Google Photos "People" view.
Everything runs on your own computer. No photos or face data leave it.

**At a glance**

- **People:** every person found in your photos, to name, merge, hide or clean up, with a **To do** list
  that walks you through it.
- **Photos:** every photo in one long list by date, loading as you scroll.
- **The menu:** People, Photos, Photos together, Calendar, Places, Family, To do, Settings.
- **Photos together**, **Calendar** and **Places:** find photos by who is in them, when and where.
- **Family:** your family as a tree (set relations on each person's **Family** tab; Whoto works out
  the rest).
- **Duplicate photos**, **Export**, automatic **Backups**, **Undo** for almost everything.
- English or Simplified Chinese (中文), light or dark (**Settings**).

## Setup (once)

You need Python 3.9 or newer.

**Windows with conda** (what `Start Whoto.bat` uses), in a terminal:

```bash
git clone https://github.com/<you>/whoto.git
conda create -n whoto python=3.12 -y
conda activate whoto
cd whoto
pip install -r requirements.txt
```

Or with plain Python:

```bash
cd Whoto
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
```

**Optional speed-up with a GPU.** Swap the `onnxruntime` package for one of these:

- **NVIDIA (Windows/Linux/WSL):** `pip uninstall onnxruntime && pip install "onnxruntime-gpu[cuda,cudnn]"`
  (the `[cuda,cudnn]` part installs the NVIDIA libraries it needs; without it, it falls back to the CPU)
- **Any GPU on Windows (AMD/Intel/NVIDIA):** `pip uninstall onnxruntime && pip install onnxruntime-directml`

Whoto picks the GPU automatically. The first lines of a scan show what it is running on.

## Use

**The easy way (Windows):** double-click **`Start Whoto.bat`**. It starts Whoto with the `whoto` conda
environment and opens http://localhost:8765 in your browser. Keep its window open while you use
Whoto; close it to stop. A library used in WSL before works too: at the first start its photo paths are
changed to Windows paths (`/mnt/d/Media` becomes `D:\Media`; a backup is saved first), and back again if
you ever run it in WSL. Everything else (scanning, folders, settings) is done from the web page.
On the very first start the library is empty: click **Add your photo folder** (or **Settings → Folders and scanning**), type the
folder's path, for example `D:\Photos`, and press **Enter**. Whoto scans it and groups the faces.

From a terminal instead:

```bash
# 1. Scan (or skip this and add folders on the Folders page after `serve`).
#    Run it again any time: only new or changed photos are processed.
python whoto.py scan "D:\Photos"            # several folders are fine too

# 2. Browse, name and fix people in your browser
python whoto.py serve

# 3. (optional) one folder per named person, or just a CSV list (also from the web page)
python whoto.py export "D:\People" --mode copy      # or: csv / hardlink / symlink

# Backups (also made automatically, see below)
python whoto.py backup            # make one now
python whoto.py backup --list
```

The first scan downloads the face models once (about 280 MB, from the InsightFace GitHub release).
Expect roughly 2–5 photos per second on a laptop CPU, and over 100 per second on a modern NVIDIA GPU
(about 140/s on an RTX 4070, reading from a Windows drive in WSL). A scan uses every CPU thread
(up to 32); change that with `--workers N`. You can stop a scan with
Ctrl+C at any time. Run the same command again and it continues where it left off.

## In the web UI

- **Photos** (second in the menu): every photo in your library in one long list, newest first (or **Oldest
  first**), grouped by month, with **Jump to…** a year. More photos load as you scroll. Duplicates are included;
  copies you left out (Duplicate photos) aren't, as they're no longer in the library.
- **To do** (at the top) is the place to start: it lists what's left, in order, with a button for each:
  **Same person?** questions, **Faces to check** in your named people, big **Groups to name**, **Duplicate photos**,
  small groups of **Strangers to clean up**, **Unsorted faces** (optional) and **Update groups**. Work from the top down.
- **Duplicate photos** (on To do): the same photo in more than one folder (copied into an album, or saved
  again smaller) counts everyone in it twice. Whoto finds them by comparing the faces and then the whole
  photo, so shots taken a second apart aren't mixed up with copies. **Copies** shows each set with the best
  one marked **Keep** (the biggest; click another to keep that instead); **Leave out the others**, or **Leave
  out all copies on this page**. Names and confirmations move to the photo you keep, the copies leave
  Whoto and scans skip them. **Your files aren't touched**, and Undo brings them back. **Nearly the same
  shot** lists photos that may be different shots (taken on a tripod, say): look before leaving any out.
  **Not copies** stops a set from showing again; **Left out** lists every copy, with **Bring back**.
- **Export** (**Export…** on People for everyone you named, or **⋯ More → Export their photos…** on a
  person's page): type a folder, for example `D:\People`, and pick **Copy the photos** (a folder per person),
  **Link the photos** (looks the same, takes no space, same drive only) or **Just a list** (`people.csv` for
  Excel). It runs in the background with a progress bar; exporting again only adds what's new. A folder
  inside the ones Whoto scans is refused (the copies would be found as new photos).
- **Calendar:** your photos by date, in four steps, with **Calendar › 2018 › September › 2 September**
  at the top to go back up. Type a name in the box at the top (as in Photos together: ↑↓ and **Enter**)
  to see the Calendar of just that person: only the years and days they're in, and only their photos
  (also the **Calendar** button on a person's page). Add more people (up to 5) to see only the days and
  photos they're **all** in. **×** on a person takes them out; **Backspace** in the empty box takes out
  the last one.
  - **Calendar:** **On this day**: today's date in earlier years, with a photo and how long ago. Then a
    card for every year with a photo, how many photos and days, and a small bar for each month.
  - **A year:** twelve small months with each day shaded by how many photos were taken (darker is more).
  - **A month:** a big calendar with a photo from each day and how many.
  - **A day:** all its photos. **Who** lists the people you named who are in them; click one to see
    only their photos that day. **Same day in other years** jumps to that date in other years, and the
    row of numbers to the month's other days with photos.
  - The ‹ › buttons, or the **← →** keys, go to the year, month or day before and after (skipping
    those without photos). Today is outlined.
  - The photo shown for a day (and on a year's card) is a random one with someone you named (a day
    without anyone named shows its first photo). It changes each time Whoto starts, and stays the
    same while it runs so pages don't reshuffle as you click around. A photo's **Same day** link opens its day here. **Show** keeps only
    photos with people, or with people you named. Photos without a date (or one that can't be read)
    aren't on the calendar; the Calendar page says how many.
- **Places:** a map of where your photos were taken, from the location phones (and some cameras) save in
  each photo. Photos are grouped into bubbles showing the newest one and how many; click one to zoom in,
  click a photo to open it. The photos in view are listed under the map. To jump to a place, type part of its
  name in the search box at the top of every page (`beij`). Type a name in the box at the top of Places (or click **Places** on their page) to
  see only their photos; add more people (up to 5) to see where they were all together. The map can't zoom out further than the whole world, so there are no empty edges around it.
  A photo's page shows its place and a small map, and the viewer shows the place next to the date.
  The locations are read in the background (under a minute for 80,000 photos, then after each scan), and
  places are named on this computer from a list of the world's towns (GeoNames, downloaded once into
  `places/`, 3.5 MB). The map pictures come from OpenStreetMap over the internet: it sees which part of the
  map you look at, not your photos or their locations. **Without internet** the map still works: Whoto
  keeps the map's code and an outline of the world's countries in `places/lib` (downloaded once, 1.9 MB)
  and draws a plainer map itself, with country and town names (towns of 15,000+ people). It switches on
  its own when the OpenStreetMap pictures can't load. To always use it (nothing goes over the internet), set
  **Map: Offline only** in **Settings**.
  **Show: All photos · With people · With people you named** (on Places and on the day pages) leaves out
  the photos without anyone in them, or without anyone you named.
- **Photos without people** (link on Places): every photo where no faces were found, by month. To check
  one for people Whoto missed, open it and use **Find more faces** or **Add a face**.
- **Backups:** Whoto saves a copy of the library (names, confirmations, answers: everything you sorted,
  not your photos) in `backups/` next to it once a day, and before the big steps: taking a folder out,
  leaving out copies, updating groups (one backup covers an hour of these, even if several start together).
  Deleting faces doesn't wait for a backup: **Undo** brings them back. The newest 2 are kept (each is about 1 GB; change it in **Settings**), plus any you make
  with **Back up now** (on Folders). A backup takes about a minute. To go back to one, stop Whoto and run
  `python whoto.py backup --restore "NAME"` (`backup --list` shows them; it saves the library as it is
  now first).
- **People:** each group of faces the tool thinks is one person. Click one and type a name.
  **Sort** them by **Most photos**, **Name**, or **Recently seen** (who's in your newest photos; each
  card then shows the month you last saw them); your choice is remembered.
  **Hover a card** for four small buttons around the face, which work right there without reloading
  the page (so you keep your place in the list):
  - **★** (top left): make a named person a favourite; favourites always come first, under
    **★ Favourites**, and the card moves there. A gold ★ removes it. (Also the **★** next to the name on their page.)
  - **Picture** (top right): choose the face shown for them.
  - **✎** (bottom right): type a name, or a new one, in place; suggestions appear as you type. Giving an
    unnamed group a name moves it to Named; an existing person's name merges the two (it asks first);
    clearing the name asks first too. **Enter** saves, **Esc** cancels.
  - **Hide** (bottom left; **Unhide** on People → Hidden): the card goes away at once.
  - Name and hide changes show on the **Undo** button (Ctrl+Z).
  **Naming a person locks it in:** later scans add new photos of them automatically.
  Don't like a group's picture? Point at it and click **✎** (or click the picture on the person's page):
  pick one of their clearest faces (**More faces** shows the next ones). Or right-click any face of them
  (in a photo, or on Review faces) and choose **Use as … picture**. Your pick is remembered.
  **Side-on faces** (seen from the side) are never picked as a group's picture on their own, and come last
  on Unsorted, Groups to name and Same person?. Whoto works out how far each face is turned from its eyes,
  nose and mouth; for faces from older versions it does this once, at the next group update (about 12
  minutes for 180,000 faces).
- **Folders** (Settings → Folders and scanning): the folders Whoto looks in, with how many photos and faces each has and
  the folders inside them. **Add a folder** (type it, for example `D:\Photos`) and it's scanned right away;
  **Scan for new photos** looks for new, changed and deleted photos. Scans run in the background with a
  progress bar (you can **Stop**; the next scan carries on), and groups are updated afterwards.
  Each photo gets a second, small look for **close-ups**: a face that fills most of the photo, or has its
  chin or forehead cut off, is too big for the detector's normal look (tested: a face filling 95% of the
  photo was never found). Shrunk with a border it's found every time. It adds about 10-15% to a scan and
  only adds faces the normal look missed. Photos scanned before this aren't looked at again; use **Find
  more faces** on one.
  Scans decode big JPEGs at half size (at least 1,400 pixels, plenty for faces), which skips the slow
  shrinking after decoding: about 15% faster scans (61 to 70 photos a second here), the same faces found
  and read. Sizes are stored as before. Reading the photos is what limits a scan; finding faces on the
  graphics card could go about twice as fast.
  **⋯ → Take out of Whoto…** removes a folder's photos and faces from the library (asks first; the files
  aren't touched; Undo can't bring them back, but a backup is saved right before).
  - **Face finder** (on Settings): **Standard** (SCRFD-10G, the fastest), **Accurate** (SCRFD-34G: on 597 of
    these photos it found 6% more faces, mostly sideways and upside-down ones in turned photos and small ones in
    the background, plus a few non-faces). Accurate is about half as fast and downloads 39 MB once (a community build of SCRFD-34G with face points, hosted by the
    Immich photo app). New photos are scanned with the chosen finder. Find more faces and the close-up look always
    use Standard (34G only takes 640-pixel images).
  - **Full rescan…** (on Folders): reads every photo again with the chosen finder, also photos scanned before
    (about 35 minutes for 80,000 photos with Accurate). Asks first and saves a backup. Faces of named, merged or
    hidden people and faces you confirmed are kept exactly as they are, also if the finder doesn't find them
    this time. Other faces keep their group and get the new box and reading. Faces you deleted can come back.
    Faces not found again that nobody named go; new faces are sorted into groups at the end. Stop keeps what's
    done (groups are updated); a full rescan always starts from the beginning.
- **A photo's page** (**Details** in the viewer): the photo, with a panel beside it:
  - **People:** every face with its name. **Name…** for faces without one, **✓ Yes** for names Whoto
    guessed, **Not them?** to say who it really is. Point at a row to see which face it is in the photo.
    With two or more named people, a link to their other photos together.
  - **When:** the date in words, and all the photos from that day (opens that day in the Calendar).
  - **Where:** the place and a small map (see Places).
  - **Camera:** camera or phone, lens, exposure, size in pixels and file size, read from the photo.
  - **File:** the name and folder, **Show in folder**, and copies of this photo found by Duplicate photos,
    each with **Leave out that one**.
  Under the photo, strips of photos from the **Same day** and **Nearby** (within 1 km, other days).
  **‹ ›** (or the ← → keys) step through the photos of the page you came from. Deleting faces is under
  **⋯ More**.
- **Find more faces** (photo page, or **Find faces** in the viewer): looks at that photo again, more closely
  than a scan (finds small or far-away faces, and close-ups). Faces already there keep their names. Faces you deleted from
  that photo come back too (you asked for it on this photo); rescans keep them deleted.
- **Add a face** (photo page, or **Add face** / **A** in the viewer): drag a box around a face Whoto
  missed, then type who it is. Whoto looks closely at that spot to recognise the face; it's saved as
  confirmed for that person.
- **Viewing photos:** click any photo to see it full screen. **←/→** (or swipe) move to the previous/next
  photo, **F** shows or hides the names on faces, **Esc** closes. **Show in folder** (or **O**) opens the
  folder in File Explorer with the photo selected (also when Whoto runs in WSL; see Troubleshooting if it
  says "Exec format error"); the photo page has the same button.
- **Sort by time:** a person's photos (and Together) are grouped by month, with a heading per month.
  Switch between **Newest first** and **Oldest first**, and use **Jump to…** to go straight to a year.
  The date is when the photo was taken (from the camera's EXIF data); photos without one come last, under
  **No date**.
- **Zoom:** scroll the mouse wheel (or pinch a touchpad) over a photo to zoom in where the pointer is;
  drag to move around; double-click to zoom in, double-click again (or **0**) to fit. **+**/**-** also zoom
  in the viewer. Zoomed in, Whoto loads the photo at full size so it stays sharp.
- **Delete all faces** (in the viewer, the **Delete** key, or on the photo page; also in a face's
  right-click menu): for photos of people you don't know. Every face in the photo is removed from Whoto,
  isn't used for grouping, and doesn't come back on a rescan. **Undo** brings them back.
- **Select faces in a photo:** click a face box (click again to unselect); selected faces turn blue.
  **Delete all faces** then becomes **Delete the N selected faces** (or press the **Delete** key).
  Right-click a selected face for **Keep selected, delete the other N**: handy for a photo of your family
  in a crowd. **Esc** clears the selection. To open someone's page from a face, right-click it → **Open …**.
- **Settings** (in the left menu):
  - **Language:** English or Simplified Chinese (中文). Place names, file names and camera details stay as they are.
  - **Appearance:** Light, Dark, or Same as system (follows your computer). Language and appearance are
    remembered in this browser.
  - **Face finder:** Standard or Accurate (see Folders above). A Full rescan (on Folders) reads your photos again
    with it.
  - **Map:** Online (map pictures from OpenStreetMap; the map server sees which part of the map you look at) or
    Offline only (a plainer map drawn on this computer; nothing goes over the internet).
  - **Backups:** how often (every day, every week, or only before big steps) and how many automatic backups
    to keep (1, 2, 3, 5 or 10). Keeping fewer removes the older ones at the next backup.
- **The search box at the top** also finds dates and places: a year (`2015`), a month (`March 2015`,
  `mar 2015`, `2015-03`, `3/2015`, `2015年3月`) or a day (`2015-03-09`, `2015年3月9日`) opens it in the
  Calendar, and part of a place's name (`beij`) lists the places you took photos in, with how many;
  picking one opens Places zoomed in on it.
- **Finding and naming people:** wherever you type a name (the **Find a person** box at the top, press
  **/** to jump there; a person's name; Merge into…; Move to…; Assign to…) suggestions appear as you
  type: part of a name is enough (start of a word first, then anywhere in the name), with each person's
  face and photo count. **↑↓** and **Enter** pick one, or choose **＋ New person**. Giving a group the
  name of someone who already exists asks before merging them.
- **Family** (a tab on a named person's page): at the top, **Add**: pick a relation (parent, child, sibling,
  half-sibling, step-sibling, spouse, ex-spouse, grandparent, grandchild, aunt or uncle, niece or nephew, cousin, relative) and
  type a name. Below, their relations as face cards in sections (Parents, Spouse, Siblings, Children, Grandparents,
  Grandchildren, Aunts & uncles, Nieces & nephews, Cousins, Other relatives); **See in the family tree** opens the
  tree on them. It reads both ways: "Parent: 丁昆" on 阿拉丁's page shows "Child: 阿拉丁" on 丁昆's.
  **×** removes one. Merging groups keeps their relations. **↶ Undo** (Ctrl+Z) takes back adding or removing one
  (also × on a worked-out one), and undoing a merge brings its relations back.
  - **Worked out automatically** (marked, with the reason): a child's sibling is a child too (阿拉丁 is 丁昆's child and
    爱丁 is 阿拉丁's sibling, so 爱丁 is 丁昆's child); children of one person are siblings (set them as half- or
    step-siblings, or × the sibling, when they aren't); a sibling's sibling is a sibling; a parent's parent is a
    grandparent, a parent's sibling an aunt or uncle, and their children cousins. Half- and step-siblings and other
    relatives pass nothing on: a parent isn't passed to the half- or step-sibling of their child.
    The two parents of a child are taken to be a couple, unless you set them as **ex-spouses** (divorced): exes are
    listed under Spouse, tagged Ex-spouse, and pass nothing on (no in-laws or step-siblings from them). Setting
    someone as spouse replaces ex-spouse, and the other way round.
    They follow your changes: remove the relation one came from and it goes too. **×** on a worked-out one and it
    isn't worked out again (setting it yourself brings it back).
- **Family → Family tree** (in the left menu; Family opens on it): one person's family. It starts empty:
  **Whose family?** type a name, or pick one of the people with the most family set. Two arrows go **down** or **up a level**; each level
  adds to the one before — **Close family** (parents, spouse, siblings, children), **+ Grandparents** (and
  grandchildren), **+ Aunts, uncles & cousins** (and nieces and nephews), **+ In-laws** (and great-grandparents).
  Between the arrows: the level's name, four bars for how far up you are, and how many people it shows. Hover the
  up arrow to see what the next level adds; a click redraws the tree at once. Each person is a card with their photo, name and
  how they're related to the person in the middle; the generations are named down the left. Every couple sits over
  its own children (a pink line with a knot between them, a line down to a bar over their children); someone who
  married in is on the outer side, with their own parents above them. Exes sit side by side with a faded dashed line crossed by //
  and no knot, their children below it (an ex who married again sits with their new spouse instead). A child's two
  parents are always side by side, even if no marriage is set (joined by a bracket). Siblings whose parents aren't known are
  joined by a bracket (dashed: half- and step-siblings). Click someone for all their relations and **Show their
  family** to move the tree to them.
- **Family → Relations**: the family as a web you can drag around, every relation as a line coloured by kind
  (parent blue, grandparent purple, aunt or uncle orange, cousin yellow, spouse pink, ex-spouse dashed pink, sibling green; fainter: worked
  out).
- **Photos together** (in the left menu; also the **Who?** box at the top of **Photos**): photos that several people (up to 5) are all in. Type a name and press **Enter** to
  add each person (**Backspace** in the empty box takes out the last one, **×** takes out anyone). **Just
  them** shows only photos with no one else in them. **Places** and **Calendar** open the map and the calendar of
  the same people. On a person's page, **Photos with…** starts from them.
- **Right-click a face box** (in the photo viewer or on a photo page) to fix just that face:
  - **Name this face…**: puts only this face in that person, confirmed (nothing else moves).
  - **✓ Yes, this is …** confirms it; **Remove from …** takes it out of the group.
  - **Delete this face**: for things that aren't faces, or faces Whoto shouldn't use at all. It's
    removed from the library, isn't used for grouping, and rescanning the photo doesn't bring it back.
    Review faces and Unsorted faces have **Delete faces** for several at once.
  After a change the viewer shows it at once, with **Undo** (or Ctrl+Z).
- **Naming or merging a group doesn't vouch for every face in it.** Clustering always makes a few
  mistakes, so Whoto keeps three kinds of faces in a named person:
  - **Confirmed** ✓: faces you confirmed, moved or assigned yourself. They never move.
  - **Came with the group** when you named or merged it. The ones that look like several others in the
    group are trusted to recognise the person. A person can have several looks (as a child and as an
    adult, say): each look backs itself up, so faces aren't pushed out for not looking "average".
    When you merge, a face that neither looks like the rest of its own group nor like the person you
    merge into comes in as **auto** instead, so a stray face doesn't become trusted.
  - **auto**: faces Whoto added on its own. They are never trusted, and must qualify again at
    every group update, so a wrong one can't pull in more wrong faces.
  - **Unclear faces** (the back of a head, turned away, dark or blurred) look alike to the face model whoever
    they are, so they don't recognise other faces, even confirmed ones, unless a person has nothing clearer.
    They stay where you put them and can still join a person themselves. (Measured on this library's
    confirmed faces: they were 5% of the faces and 75% of the mix-ups. Leaving them out of recognising
    took faces put with the wrong person in a re-grouping test from 13 to 0.)
    Side-on faces are grouped like any other: in the same test none was put with the wrong person, and
    treating them as unclear only left more of them unplaced (6.5% instead of 2.6%).
  - **Growing up:** a face that just misses the usual bar can still join a named person if it matches the
    faces of them you confirmed from within 2 years of the photo (a slightly lower bar, and clearly closer to
    them than to anyone else). Children change; their faces from the same years match best.
- **At a group update** a face that isn't confirmed only leaves a named person for a better place: another
  named person it clearly fits better, or a group that is mostly someone else's faces. Unsure faces with
  nowhere better to go stay, and Review faces marks them. A person's page shows what joined or left at
  the last group update.
- **Selecting faces or groups** (Review faces, Unsorted, Strangers, Look-alikes): the bar at the top shows
  only **Select page** (and **Confirm whole page** on Review faces) until you click something; then it shows
  how many are selected, **Clear** and what you can do with them.
- **Review faces:** faces that might not be the person are marked **check**, and the page shows how many are already
  confirmed. Switch between **Least sure first** (for finding faces that don't belong) and **Most sure
  first** (for confirming whole pages quickly). Click faces to select them (**shift-click** selects
  everything from the last face you clicked). Select the wrong ones and use **Not this person** or
  **Move to…**. **Confirm selected**, or **Confirm whole page** to confirm every face on the page you
  didn't select. Confirmed faces leave the page, so it then fills with the next unconfirmed faces
  (**Confirm whole page and show more** at the bottom does the same without scrolling back up).
  Two tabs at the top split the faces: **Not confirmed** (the default) and **Confirmed ✓**, to see
  everything you've confirmed. On Confirmed you can still use **Not this person**, **Move to…** or
  **Delete faces** on any you got wrong.
- **Photos and People load as you scroll:** a person's photos, Calendar days, Photos together, Photos
  without people and the People page have no page buttons; the next photos appear as you near the bottom
  (and the photo viewer's → arrow keeps going past them). **Jump to** a year far down opens there, with
  **↑ Show earlier** at the top for the photos before it.
- **Show N per page** (Review faces, Unsorted, Strangers, Same person?): these keep pages, because
  **Select page** and **Confirm whole page** work on one page at a time. Show more at once, for example
  1,000 or 2,000 faces. Remembered for next time.
- **Look-alikes** (a tab on a person's page) shows faces that look like them but aren't in their group:
  ones that weren't close enough to be added, and ones Whoto gave to someone else (handy for telling
  look-alike relatives apart). Pick the right ones and click **Yes**, or **Not *name*** so they aren't shown again.
- **Same person?** shows one person at a time with every group that might be them, likeliest first
  (named people first). Click the groups that are them (**Select very likely** picks the likeliest),
  then **Yes for selected, No for the rest**: the selected groups are merged in, and you won't be asked
  about the others again. **Yes for selected only** leaves the others for later; **Skip** moves on.
  **Pairs** shows the old one-question-at-a-time view. Either answer keeps the groups as people (their
  faces still get checked, see above).
- **Undo:** **↶ Undo** at the top (or Ctrl+Z) takes back your last change: an answer, merge, name,
  confirm, remove, move, hide or break up. Press it again to go further back (up to 50 steps). Updating groups
  clears the history, because faces move around.
- **A person can be in a photo more than once** (a collage, a mirror, a photo of a photo, a screen):
  - Faces you name, move, confirm or merge yourself always stay, also through Update groups.
  - When Whoto sorts on its own, it adds a second face of someone in a photo they're already in when
    it clearly looks like their other face there. That catches collages and copies, and keeps out the
    backs of heads and blurry look-alikes (a sibling next to them) that would otherwise slip in.
  - A collage of very different looks (a baby and an adult picture of the same person) isn't matched on
    its own: name those faces yourself and they stay.
  - Same person? doesn't ask about groups that are often side by side in photos (once or twice is asked).
- **Same person split in two?** Give both groups the same name and they merge, or use **Merge into…**.
- **Unsorted faces:** faces that appear fewer than 3 times, or are small or blurry. You can assign them by hand.
  Tabs split them up: **Worth a look** (the default, and the number on To do): clear faces in photos where
  people you named are, often relatives and friends; **Other clear faces**; **Small or unclear** (mostly
  background and crowds); and **All**. Faces that don't matter (strangers, crowds, posters, TV): select them
  and **Delete faces**. Undo brings them back.
  - **Show by photo:** one row per photo with its unsorted faces and one **Delete** button for all of them
    (it asks first; the photo stays).
- **⋯ More** (on a person's page) has the bigger steps, each explained: **Merge into…**, **Hide**,
  **Break up group** and **Delete all faces…**.
- **Hide:** keeps strangers or people you don't care about out of the list. They stay hidden as new photos come in.
- **Strangers to clean up** (on To do): every group you haven't named, fewest photos first: mostly people in the
  background of your photos. **Groups seen on one day only** count as strangers too, however many photos (they
  get a **one day** tag, and **One day only** shows just them): someone you know turns up on many days, a tour
  guide or wedding guests only on that one. (Here 9 of 138 named people were seen on one day only, all with 1-5
  photos, but 64% of unnamed groups; 306 groups with more than 10 photos moved from Groups to name to here.)
  Filter by size (**≤ 3 / 5 / 10 / 25 photos**, or any number), click the groups
  you don't know (shift-click selects a range; the bar shows how many faces that is), then **Hide selected**
  or **Delete their faces…** (asks first; click the red **Delete N faces** button). **open ↗** opens a group to name it. Undo
  takes back either step.
- **Delete all faces…** (on a person's page, under **⋯ More**): for a group of strangers. Every face in the group is removed from
  Whoto and doesn't come back on a rescan (your photos aren't touched). It always asks first: click
  the red **Delete N faces** button to go ahead (Enter or Esc cancels). **Undo** brings them back. To keep the faces but drop the group, use **Break up group**.
- **Update groups** (on To do): sorts every face you haven't confirmed again, using everyone you named and
  confirmed. Your names and fixes are always kept. To do shows how many changes you've made since the last one.
- **Start over:** `python whoto.py reset --yes` removes every group, name, confirmation and answer
  (photos and faces stay) and groups again from scratch. It first saves a backup in `backups/`; to undo,
  run the `backup --restore` command it prints.

## Tuning

```bash
python whoto.py cluster --threshold 0.55   # stricter: fewer mix-ups, more split groups
python whoto.py cluster --threshold 0.45   # looser: fewer splits, more mix-ups
python whoto.py cluster --min-faces 2      # also create groups for people seen only twice
python whoto.py scan "D:\Photos" --det-size 960   # find smaller faces in group shots (slower)
python whoto.py stats
```

Start with the defaults. Name your main people first, then update groups (on To do). Named people pull the
right faces toward them, so quality improves as you go.

## Troubleshooting

- **"Couldn't open the folder: Exec format error" (Show in folder, in WSL):** WSL can't start Windows
  programs. This happens when systemd is turned on in WSL (`systemd=true` in `/etc/wsl.conf`). Fix it once
  in a WSL terminal: `echo ':WSLInterop:M::MZ::/init:PF' | sudo tee /usr/lib/binfmt.d/WSLInterop.conf`,
  then `wsl --shutdown` in Windows PowerShell, and start Whoto again. `cmd.exe /c ver` in WSL then
  prints the Windows version instead of the error.
- **The page doesn't open:** Whoto isn't running, or something else uses port 8765. Start it again, or run
  `python whoto.py serve --port 8766` and open that port instead.
- **Something looks wrong after a change:** **↶ Undo** (Ctrl+Z) takes back the last steps; for bigger
  problems, restore a backup (see Backups).

## Where data lives

Everything is kept in the same folder as `whoto.py`: `library.db` (all faces and names, in one
SQLite file), `library.faces.npz` (a copy of the face data for speed; rebuilt automatically if
deleted), `backups/` (about 1 GB each for a library of 80,000 photos), `models/`, `places/` (the list of towns, for place names) and the `cache/` of thumbnails. Move or back up the folder and your data goes
with it. Use `--db path\to\other.db` to keep separate libraries. To start over, delete `library.db`.
Your photos are never modified, moved or uploaded. (The only things fetched from the internet are the
face models and the list of towns, once each, and the map pictures on Places.)

## Tests

Before changing `whoto.py`, and again after, run the tests (about 20 seconds):

```bash
pip install -r requirements-dev.txt   # once
python -m pytest
```

They build small made-up libraries in a temporary folder, so your own library, thumbnails and models are never
touched. They check that grouping finds the right people and the fast maths gives the same answers as the plain
version, the family rules, that only Whoto's own pages can use it, backups and putting one back, export folder
names, and that every page loads in English and Chinese. With [Node.js](https://nodejs.org) installed they also
check the JavaScript on every page.

## How it works

1. **Detect:** SCRFD finds faces and 5 landmarks (eyes, nose, mouth corners).
2. **Align and embed:** each face is straightened to 112×112, and ArcFace turns it into 512 numbers.
   Photos of the same person give similar numbers.
3. **Group:** each face is linked to its closest look-alikes, and the "Chinese whispers" algorithm
   splits that graph into people. Faces close to an already-named person join that person.

The models are InsightFace's `buffalo_l` pack, licensed for non-commercial use. That's fine for a
personal tool, but you would need different models before selling or publishing this as a product.
