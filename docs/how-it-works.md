[← Whoto](../README.md)

# How it works

Whoto does the same job as the "People" feature in phone photo apps, in five steps.
For the models, formulas and measurements, see [Methodology](methodology.md).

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

## 1. Find faces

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

## 2. Straighten each face

People tilt their heads and stand at different distances. Using the 5 points, each face is turned, scaled and cropped to a
**112 × 112 pixel** picture with the eyes, nose and mouth always in the same place. Whoto also works out how far each face is
**turned to the side**; side-on faces are never picked as anyone's picture.

## 3. Turn each face into 512 numbers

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

## 4. Group look-alike faces into people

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
or unclear (score under 0.65)**, go to **Unsorted faces**, where you can sort them by hand.

## 5. Update groups, learning from you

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

## Searching for photos

A search like *Anna at the beach in 2019* is read in two steps:

1. **Names, places and dates** are picked out with simple rules, and only photos that fit them are kept.
2. **The rest** ("beach") goes to a second AI model, **SigLIP 2** by Google. It turns every photo, and your words, into 768 numbers, so that a photo of a
   beach and the word "beach" come out alike. The closest photos come first.

This model is optional: you turn it on in **Settings**. Like the face models, it runs on your computer. [More about it](methodology.md#searching).
