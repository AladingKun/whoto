[← Whoto](../README.md)

# Methodology

*For developers and researchers: the technical version of [How it works](how-it-works.md).*

## Overview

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

## Detection and alignment

A photo is decoded to at most 2048 pixels and seen twice: at 640 × 640, and at 320 × 320 with a 25% black border. The second look finds
faces too large for the first. Detections scoring at least 0.5 are kept, with non-maximum suppression at IoU 0.4, and faces under
20 pixels are dropped. The five landmarks (eyes, nose, corners of the mouth) give the similarity transform to a 112 × 112 crop.

## Embedding

The encoder *f* maps an aligned crop *x* to a unit vector, so the similarity of two faces is the cosine of the angle between them:

```math
z_i = \frac{f(x_i)}{\lVert f(x_i) \rVert_2} \in \mathbb{R}^{512}, \qquad s_{ij} = z_i^\top z_j
```

One threshold, τ = 0.5 (`--threshold`), sets the scale for every decision below. Neighbour searches are exact, not approximate.

## Step 1: matching to named people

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

## Step 2: clustering the rest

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

## Asking the user

**Same person?** picks the pairs of groups worth a question. Two groups *A* and *B* (up to 60 of the clearest faces each) are compared by
their median best match, which a few wrong faces in either group hardly affect:

```math
S(A,B) = \tfrac{1}{2}\Big( \underset{a \in A}{\mathrm{median}} \max_{b \in B} s_{ab} + \underset{b \in B}{\mathrm{median}} \max_{a \in A} s_{ab} \Big)
```

A pair is asked about from τ − 0.10, or τ − 0.15 if one of them has a name. Groups often seen in the same photo are left out: they are two people.
Each answer becomes a merge or a cannot-link constraint.

## Searching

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

## What was measured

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

## Evaluation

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
- **Order matters.** Answering 25 **Same person?** questions first, about groups without a name, put no face under a name. So To do starts with naming the biggest groups
  while fewer than 20 people have a name.

**Tried and left out: a margin for every match.** A face would only join its best person if the second best is clearly further away. On confirmed faces with their year
hidden, a margin of 0.05 stopped 23 wrong faces, but also about 140 right ones. A margin of 0.10 stopped 34, and about 800 right ones. The rules that use a margin (ageing and hard faces) keep it.

To compare two versions of the code, or two thresholds, run both with the same `--seed`: the same faces are hidden.

```bash
python -m whoto evaluate                                    # every test, 3 runs each (about 25 minutes on a CPU)
python -m whoto evaluate --tests year --threshold 0.45      # try another threshold
python -m whoto evaluate --names --json results.json        # who was mixed up with whom; save the numbers
```

## Limits

- **One private library.** The numbers come from one person's photos, and the design choices were made on the same library. They aren't a
  benchmark, the data can't be shared, and other libraries may behave differently.
- **Labels made with the tool.** Faces were confirmed in Whoto, where its own grouping is what the user sees first. That can make results look
  better than they are.
- **Inherited bias.** Face recognition models can be less accurate for some groups of people, such as children. This hasn't been
  measured here.
- **Fixed encoder.** It can't learn what sets two similar relatives apart. A small layer trained on the confirmed faces is a possible next
  step. It isn't built, and would have to beat the current method on people and years it wasn't trained on.

## References

1. J. Guo, J. Deng, A. Lattas, S. Zafeiriou. *Sample and Computation Redistribution for Efficient Face Detection.* 2021. [arXiv:2105.04714](https://arxiv.org/abs/2105.04714)
2. J. Deng, J. Guo, J. Yang, N. Xue, I. Kotsia, S. Zafeiriou. *ArcFace: Additive Angular Margin Loss for Deep Face Recognition.* 2018. [arXiv:1801.07698](https://arxiv.org/abs/1801.07698)
3. Z. Zhu et al. *WebFace260M: A Benchmark Unveiling the Power of Million-Scale Deep Face Recognition.* 2021. [arXiv:2103.04098](https://arxiv.org/abs/2103.04098)
4. C. Biemann. *Chinese Whispers: an Efficient Graph Clustering Algorithm and its Application to Natural Language Processing Problems.* TextGraphs, 2006. [ACL Anthology W06-3812](https://aclanthology.org/W06-3812/)

5. M. Tschannen et al. *SigLIP 2: Multilingual Vision-Language Encoders with Improved Semantic Understanding, Localization, and Dense Features.* 2025. [arXiv:2502.14786](https://arxiv.org/abs/2502.14786)
