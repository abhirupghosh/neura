# Neuron grammar — structural landscape of the animation language

**Status:** v0.1 draft, 2026-07-20 · logged from the 4-panel rule board + code archaeology · pending ratification
**Verified:** geometry & census machine-checked against the `v2-neuron.ts` path data and the totem SVG (2026-07-20); remaining rule-logic gaps are logged in §10, not silently resolved.
**Sources:** Figma "Two Neurons" frame `39:83879` (solids `39:83878`) · [`app/v2-neuron.ts`](../app/v2-neuron.ts) · static totem in [`app/index.html`](../app/index.html) (the canon home, formerly `v2.html`) · [`sketches/neuron-network/sketch.js`](../sketches/neuron-network/sketch.js)

This is the first document of the animation-language effort: before defining motion, we log
the **construction grammar** — what a neuron *is*, what a stem *is*, and the exact rules by
which they connect. Everything below is already true of the shipped hero totem; the point of
writing it down is that the upcoming *network* of moving, connecting neurons must be built
from these same rules and nothing else.

---

## 1. Ground rules

- Everything lives on a **square lattice**. The unit cell is **u** (24 px in the 1512-wide
  design frame; live `u = vw / 63` — see `buildLayout()` in `v2-neuron.ts`).
- Two pigments only: **ink** (`#727272`, `INK`) on **paper** (the page ground, `#f5f5f5`
  family — `GAP_RAMP[0]`).
- Everything is **axis-aligned**. Nothing rotates at rest; the lattice has no diagonal cells,
  only diagonal *adjacency* through shared vertices.
- Every mark is derived from one generator: the cell's **inscribed circle** (radius u/2,
  tangent to all four cell edges).

## 2. The three primitives

| primitive | polarity | definition | code |
|---|---|---|---|
| **dot** | positive | ink disc inscribed in one cell | `P_SPIKE` |
| **stem cell** (knockout cell) | negative | the cell's four corner webs — an ink square with the inscribed circle punched out to paper | `P_STEM` |
| **corner web** | joint material | the residue between one cell corner and the inscribed circle's quarter-arc — the region `corner square minus quarter-disc` | the 4 sub-paths of `P_STEM`; the seal paths in `P_ELBOW_*` / `P_CENTER` |

The corner web is the **fusion quantum** of the whole system: a stem cell is *exactly* four
of them, and every diagonal joint is sealed with them. There are no other shapes. (It is the
same corner motif that builds the quatrefoil brand lattice — the neuron and the wave banner
share one formal vocabulary.)

## 3. The two joint laws

Connections come in exactly two kinds, and each has exactly one law. (Connection and
adjacency are not the same thing — see the joint-declaration clause under Law D.)

### Law O — orthogonal adjacency = tangency (no added ink)

Occupants of vertically/horizontally adjacent cells simply sit next to each other. Nothing
is added.

- **dot ↔ dot** — kissing beads: circles tangent at the shared edge midpoint (the head's
  spike pairs).
- **stem cell ↔ stem cell** — flush blocks: the shared edge dissolves and the run reads as a
  continuous ink band with a row of paper portholes *(rule board, panel 3)*.
- **dot ↔ stem cell** — the disc kisses the block face *(panel 1: stem meeting a
  vertical/horizontal tentacle tip)*.

Law-O contact is automatic on placement: visually there is no difference between an
incidental kiss and a declared connection. What a contact *means* — whether a signal may
cross it — is topology, declared by the construction, not by the pixels.

### Law D — diagonal joints = the four-web seal

Diagonally adjacent cells share exactly one lattice **vertex**. A diagonal **joint** is
sealed by making **all four corner webs incident to that vertex ink** — one web in each of
the four cells that meet there. The invariant is always the same; how many webs must be
*added* depends on the polarity of the two parties, because knockout cells already own
their corner webs:

| joint | webs pre-filled | webs added |
|---|---|---|
| dot ↔ dot (head-internal) | 0 | 4 |
| dot ↔ stem cell *(panel 2: stem fusing a diagonal tentacle)* | 1 — the stem cell's own corner | 3 |
| stem cell ↔ stem cell *(panel 4: diagonal stem run)* | 2 — each cell's own corner | 2 |

**Joints are declared, not automatic.** Law D governs *declared* joints, not diagonal
adjacency per se: two diagonally adjacent occupants are joined only where the construction
says they connect. Undeclared diagonal neighbours stay unsealed — and never touch: the
inscribed discs of diagonally adjacent cells are (√2−1)u ≈ 0.41u apart at closest approach.
The head itself depends on this distinction — of its 16 diagonal dot–dot adjacencies, only
8 are joints (§4).

Added webs land wherever the four cells around the vertex dictate — in **dot cells** (the
dot keeps its disc; the web fills that cell's corner) or in **otherwise-empty flanking
cells**. Only a knockout cell pre-fills its own web. Webs in otherwise-empty cells are
**joint material — solder** — not occupants: they exist only because the seal exists, and
they are removed if the joint is broken.

A declared joint is sealed **fully or not at all**. There is no partial fuse.

## 4. The neuron head — a fixed 7×7 composition

The head is not free-form: it is one canonical figure, 7×7 cells (168×168 design px),
generated entirely by the two laws above.

```
col:      0    1    2    3    4    5    6
row 0     ·    ·    ·    S    ·    ·    ·
row 1     ·    E    ·    S    ·    E    ·
row 2     ·    ·    e    c    e    ·    ·
row 3     S    S    c    ◎    c    S    S
row 4     ·    ·    e    c    e    ·    ·
row 5     ·    E    ·    S    ·    E    ·
row 6     ·    ·    ·    S    ·    ·    ·

S = spike dot (free solid)        c = cardinal dot (part of center solid)
e = inner elbow dot   E = outer elbow dot (diagonal tentacle tip)
◎ = the hub — an EMPTY cell whose four corner webs are ink (paper circle rings out)
· = empty paper (added-web solder may live here when a seal demands it)
```

Derivation — the two laws applied to a *declared joint set*, nothing else:

1. **Hub.** Place four **cardinal dots** N/W/E/S of an empty center cell. Each diagonal
   pair (N–W, N–E, S–W, S–E) is diagonally adjacent through one corner of the center cell;
   seal all four with **Law D**. The union of those four seals covers all four corner webs
   of the center cell — so the center cell *becomes* a knockout without ever being placed:
   **the paper hub hole is emergent**, not drawn.
2. **Diagonal tentacles (×4).** Continue each diagonal outward with two more dots (inner
   `e`, outer `E`). The inner dot kisses two cardinal dots (Law O) and takes a declared
   diagonal joint **with the hub cell itself**: once step 1's seals exist the hub *is* a
   knockout occupant, so this is a dot ↔ knockout joint whose four webs are already
   supplied by the sibling hub-corner seals. Each hub-corner seal therefore serves three
   roles at once — cardinal-pair fuse, hub corner, inner-elbow weld. The outer dot seals
   to the inner one with its own Law-D seal.
3. **Orthogonal tentacles (×4).** Stack two more dots straight outward from each cardinal
   dot — pure Law O, kissing beads, no webs ever.

Census: **20 dots**, **8 declared joints / sealed vertices** (4 hub corners + 4 arm
joints), **32 webs** (8 × 4), and the four true frame-corner cells stay empty — they are
exactly where an incoming diagonal stem cell will land.

The figure contains 16 diagonal dot–dot adjacencies; the **other 8 are non-joints** by
declaration: each inner elbow `e` sits diagonal to the first spike of both neighbouring
orthogonal tentacles (e.g. {(2,2),(3,1)} through v(3,2)). No seal, no contact — machine-
checked against the path data: no webs exist at those 8 vertices in either the engine or
the totem SVG.

### Ports

A head exposes **8 ports**. Each port is a tip dot plus an **outward vector** — the
tentacle's own direction — and a *connection* is a declared joint in the cell that vector
points to:

- **4 orthogonal ports** — tip dots (3,0)↑, (0,3)←, (6,3)→, (3,6)↓. Connection = Law O:
  the first stem cell sits in the cell straight beyond the tip.
- **4 diagonal ports** — outer elbow dots (1,1)↖, (5,1)↗, (1,5)↙, (5,5)↘. Connection =
  Law D: the first stem cell sits in the cell diagonally beyond the tip (a head
  frame-corner cell) and the shared vertex is sealed.

The axis rule is absolute: **a port connects only along its outward vector**. Orthogonal
ports never fuse diagonally; diagonal ports never connect orthogonally — nor on their
anti-diagonal. Incidental adjacency of a passing stem to any head dot is not a connection
and adds no ink; whether a stem may occupy a fused port's flank cells at all is open (§10).

### Rigid-solid decomposition (the motion layer's view)

The same 20 dots + 32 webs regroup into **13 rigid bodies** (Figma solids frame,
`HEAD` in `v2-neuron.ts`): 1 **center** (4 cardinal dots + all 16 hub-corner-seal webs),
4 **elbows** (2 dots + their 4 arm-seal webs each; A = NW–SE axis, B = NE–SW axis),
8 **spikes** (1 free dot each). Seal ownership matters for motion: hub seals travel with
the center, arm seals with their elbow — when a spring stretches a joint, the solder goes
with its owner and the joint visibly opens.

## 5. Stems

A **stem** is a free-form run of stem cells (knockout cells), one per lattice cell,
connecting head ports to head ports — or to a **page anchor** (the hero's band edge is the
only anchor so far). Runs compose per-joint:

- consecutive cells v/h adjacent → **Law O** (flush band, panel 3);
- consecutive cells diagonally adjacent → **Law D** (2 + 2 seal, panel 4);
- direction may change anywhere; every consecutive pair is judged by its own law.

**The L-turn vertex (known under-specification).** A 90° turn in an orthogonal run — cells
(0,0),(1,0),(1,1) — leaves the inner vertex v(1,1) with 3 of its 4 webs inked *for free*
(each knockout brings its own corner) while the outer flank's web stays paper, and makes
the two non-consecutive end cells diagonal neighbours. The straight hero stem never hits
this. The natural reading under the declared-joint rule: nothing is added, the
across-the-turn adjacency is a non-joint, and the ¾-inked vertex is simply what a turn
looks like — but this is unratified (§10).

In the shipped hero the stem is the degenerate case: one straight vertical run from the
neck port to the page band, one cell per row (`stemN` rows, computed to the viewport).

## 6. Head ↔ stem connection (the four board rules)

1. **Stem → orthogonal port** *(panel 1)*: place the first stem cell in the cell straight
   beyond the tip dot. Law O — nothing added.
2. **Stem → diagonal port** *(panel 2)*: place the first stem cell in the cell diagonally
   beyond the tip dot (a head frame-corner cell) and seal the shared vertex with Law D —
   the stem cell brings 1 web, **3 are added** (the tip dot's cell corner + the two
   flanking cells, e.g. (1,0)/(0,1) for the NW port — the fuse's only solder-in-empty-cells;
   the corner cell itself is occupied by the stem cell). The stem *fuses* into the tentacle.
3. **Stem cell → stem cell, v/h** *(panel 3)*: Law O, no treatment.
4. **Stem cell → stem cell, diagonal** *(panel 4)*: Law D, 2 pre-filled + **2 added**
   flanking webs.

Axis compatibility is the load-bearing constraint: **orthogonal ports never fuse
diagonally; diagonal ports never connect orthogonally.**

## 7. Canonical instance — the v2 hero totem

- Static fallback: the SVG in `index.html` (`.v2-totem__glyph`, viewBox `0 0 168 336`) —
  the 7×7 head + 7 stem cells, all paths verbatim from Figma, plus the CSS spine.
- Live engine: `v2-neuron.ts` — the 13 head solids + one stem-cell solid per row,
  pre-rasterized to sprites, each chasing its target through an underdamped
  spring-damper (mass-scaled: center 2.0, elbow 1.1, stem 0.7, spike 0.6).
- The bottom two neck cells (`nk = -1/-2`) are conduit-special-cased only for the pulse
  color pass; structurally they are ordinary Law-O joints.
- **Network demo:** [`/network`](../app/network.html) ([`app/network.ts`](../app/network.ts)) —
  a generated multi-neuron network built from this grammar. `validateNetwork()`
  machine-checks the §9 invariants across seeds (`bun test network.test.ts` in `app/`).
  Where §10 is still open, the demo picks provisional defaults pending ratification:
  L-turns keep the natural ¾-vertex reading, one stem per port, and the signal
  grammar is cascade with 0.55 per-hop decay and a ~1.1 s refractory gate. On
  clearance (Q11) the demo runs a split ruling: **generation** keeps ≥1 cell between
  independent stems (it reads beautifully), while **interactively-spun webs may
  overlap and cross** — routing prefers free space via a soft cost but never fails
  on congestion, and the liquid layer welds crossings. The strict clearance logic is
  preserved as `validateNetwork(net, {clearance: true})` / `connectHeads(…, clearance)`.
  New webs are born organically: cells grow in one after another from the carried
  head toward the target, and the confirming spark fires only once the web has
  fully formed. A lab variant lives at [`/network-lab`](../app/network-lab.html)
  (same engine, configured via stage data-attributes): half-size unit cell
  (126-column lattice) and click-to-grow — clicking empty lattice places a new
  head via `placeHead()` (bounds + ring separation + stem clearance checked) that
  blooms open from its center. Motion-layer behaviors (not statics): carrying
  a head near another spins a new stem between them through the same `connectHeads`
  rulebook, and stems render **liquid**: a silhouette layer of pre-dilated ink
  shapes runs through a gooey filter (blur + hard alpha threshold) so touching
  bodies weld into one mercury contour — a resting seal reads as a single merged
  star — while the exact crisp grammar geometry draws on a layer above. Under
  strain the silhouette necks and snaps like mercury; the crisp layer never lies.

## 8. Existing motion landscape (what the language will build on)

Logged so the animation language starts from what already moves:

- **`v2-neuron.ts`** — solid-body chain: underdamped spring-dampers per solid with
  golden-ratio-sequenced individuality (phase salts, frequency/amplitude detunes); a slow
  traveling sway wave rooted at the anchor (envelope 0 at band → 1 at head); drag-extend
  in tension / wobbly retract; hover attraction + move ripples applied to spring **targets**
  only; the **action potential** — a pulse front travels up the stem and ignites the head
  radially, with strictly **discrete** 4-level color ramps (`GAP_RAMP` paper→orchid,
  `WEB_RAMP` ink→orchid; one flat color per shape per frame, never a gradient);
  reduced-motion = no wave, damped drag, settle-and-stop.
- **`app/quatrefoil-wave.js`** (CORE) — the origin recipe the neuron borrows: sprites at
  settled scale×DPR, sim culling, accumulated wave phase, EMA-smoothed dt, engage
  low-pass on pointer gates, deterministic per-unit individuality (grid-position-seeded
  hashes; jitter ships off by default — the traveling wave already de-synchronizes units).
- **`sketches/neuron-network/`** — the earlier *network* study: blue-noise soma placement,
  ~2-nearest-neighbor edges, L-shaped circuit-trace axons (straight sub-cell lines in the
  *free* mode), cascade firing with decay, and
  the three grid-quantization motion models to choose between (**smooth + snap**,
  **hard snap**, **free**).

## 9. Invariants (authoring checklist)

- [ ] Everything on-lattice; nothing rotated at rest.
- [ ] Every ink mark is a dot, a stem cell, or a corner web — nothing else.
- [ ] No partial webs; a declared Law-D seal is all-4-or-nothing.
- [ ] Undeclared diagonal adjacencies carry no webs (the head's 8 e↔spike non-joints are
      the reference case).
- [ ] Law-O joints never take webs.
- [ ] Orthogonal ports connect orthogonally only; diagonal ports diagonally only.
- [ ] Heads are the fixed 7×7 figure — morphology never varies (contrast: the sketch's
      randomized somas predate this grammar).
- [ ] Solder webs have an owner solid (motion) and die with their joint.
- [ ] Color is discrete-level only (`level()` quantization), one flat color per shape.
- [ ] Reduced motion: settle to a static (or settle-and-stop) frame, ambient firing paused
      — the repo artifact contract makes this mandatory.

## 10. Open questions (resolve before the network engine)

1. **Stem branching** — are T/Y junctions legal, and what does a 3-way joint look like?
2. **Stem crossing** — may two stems cross? Over/under treatment on a 2D lattice?
3. **Head–head adjacency** — can two heads connect port-to-port with a zero-length stem
   (or a single shared stem cell)?
4. **Port capacity** — one stem per port? May all 8 ports be occupied simultaneously?
5. **Mixed joints at one cell** — a stem cell taking an O-joint and a D-joint at once
   (turning between axes) is implied legal; ratify.
6. **Ownership of stem-to-stem solder** — which solid carries the 2 added flanking webs
   when both neighbors are independent moving bodies?
7. **Motion model for the network** — pick between the three quantization modes from
   `sketches/neuron-network` (smooth+snap / hard snap / free) for somas-in-motion.
8. **Degenerate stems** — minimum stem length between two heads (0, 1, or more cells)?
9. **The L-turn ruling** (§5) — ratify the ¾-vertex reading (nothing added, non-joint),
   or decide a turn implicitly completes the seal with a 4th web in the outer flank.
10. **Flank occupancy** — may one cell be both a stem cell and another joint's flank? If a
    flank's web is pre-filled by an unrelated knockout, does it satisfy the seal — and who
    owns that web when the doc says solder dies with its joint? A zigzag run puts solder
    from two seals into the same flank cell — legal?
11. **Incidental adjacency & clearance** — flush parallel stems visually merge under
    automatic Law-O contact; runs one cell apart create diagonal adjacencies. Is there a
    minimum clearance between independent stems?
12. **Stem elasticity** — the hero's contract is *lattice-legal at rest, off-lattice
    spring targets in tension*. Is that the network-wide law, and when does a stretched
    or compressed stem re-route and re-quantize its cell run?
13. **Signal grammar** — pulse direction and ownership per stem; arrival behavior at a
    head (ignite only, or re-emit on other ports? per-hop decay like the sketch's
    `CASCADE_KEEP 0.55`? a refractory period?); and the generalized conduit rule for the
    last cells before a port (the hero's `nk` cells cover only the orthogonal neck).
14. **Network lattice & anchors** — same `u = vw/63` page grid or a standalone world?
    What, if anything, is pinned (soma spring homes as in the sketch, a page band edge,
    nothing)?

## 11. Flower figures — the hub-page morphs (2026-07-30)

**Sources:** Moodboard file `lrH9foylvBcmFE9dD8l8Ts` frame `513:1759` (four flowers,
exported verbatim to [`app/tools/flowers/frame.svg`](../app/tools/flowers/frame.svg)) ·
generator [`app/tools/flowers/gen-figures.ts`](../app/tools/flowers/gen-figures.ts) →
generated data [`app/v2-figures.ts`](../app/v2-figures.ts) · engine `v2-neuron.ts`.

The hub pages grow **flowers** from the same totem seat the home hero grows the neuron
(grid columns 26–33), and the figure is **persistent across the MPA**: on `pagehide` the
live solid state is stashed (sessionStorage), and the next page's engine seeds each of
its solids from the nearest stashed solid (same class preferred — head/stem/leaf, with
many-to-one pairing deliberate), so the springs *morph* one figure into the next under
the view-transition tint crossfade. **Arrival choreography (ruling 2026-07-30 — never
random; retuned 2026-07-31):** the stem animates vertically upward and the head
radially outward. A fresh mount SPROUTS — the head node starts at the band anchor and
springs up, the bead stack stretching beneath it — while the crown's solids start
furled on the head center. A cross-page arrival keeps the stem (seeded row-per-row
from the handoff, plus a quick bottom-to-top one-cell wave) and blooms the new head
radially out of the center. **Every spring releases immediately at full rate** — the
`/network-lab` click-to-grow contract; there are no holds and no frequency glide
(both removed 2026-07-31: the glide made the heavy flower solids read sluggish). The
inner-to-tip radial character comes from travel distance alone — tips fly farther, so
they arrive last, leaves budding out of the stem column on the same law. A 0.85 s
arrival window survives only so layout rebuilds don't re-home the head mid-sprout
(grabbing the head ends it); reduced motion skips it all and paints the rest pose;
speculation-rules prerendered pages defer seed + grow to `prerenderingchange`
(mount-time storage predates the handoff, and the animation must not play unseen).

**Vocabulary finding (machine-checked):** the flowers introduce **zero new shapes**.
All 716 filled paths in the Figma frame are the grammar's two primitives — the cell's
inscribed disc and the quarter corner web — colored. A filled square is disc + 4 webs;
petal edges round outward by omitting webs; the yellow flower's stem is an *inverted*
knockout (mid-green webs, dark disc). Each flower is 7×14 cells: a 7×7 head on the
neuron head's exact footprint over a 7-row body (stem col 3 + leaves).

Rigid-solid decompositions (the flower analog of the neuron's 13-body solids frame;
tables live in the generator, coverage-asserted against the parsed vectors):

| figure | head solids | body | notes |
|---|---|---|---|
| red | 9 — 4 welded spike **capsules**, 4 elbow dumbbells (+solder), 5-cell center | bead stem, two 3×3 leaf clusters | the neuron's own layout: filled yellow hub, olive cardinals, dark-red elbows |
| pink | 5 — 4 six-cell petals, 3×3 center | alternating bead/half-knockout stem, berry-pair leaves | |
| blue | 13 — 4 tips, 4 three-cell arms, 4 corners, 3×3 center | capped solid-square stem, two 3×3 leaves | keeps the **emergent paper-hub hole**; checkerboard via per-corner web colors |
| yellow | 5 + 2 — 4 nine-cell petals, plus-center, **2 green neck conduits** in rows 5–6 | inverted-knockout stem, asymmetric leaves | the neck cells take the neuron's `nk` conduit role in the pulse pass |

Page mapping (`PAGE_FIGURE`): products→pink, solutions→red, customers→blue,
pricing→yellow, resources→blue (shared with customers, its nav child; ruling
2026-07-30 — every themed page flowers, the neuron lives on the home hero only).
The nav's Pricing item is parked on /book-a-demo, so the yellow flower is
reachable at /pricing by URL until pricing un-parks. The neuron itself is
emitted from this grammar in the same cell vocabulary —
`tests/verify-neuron.ts` (32 checks, incl. exact palette sampling) passes unchanged
against it, so one render path draws all five figures.

Provisional, pending ratification: **lit ramps** for flowers are auto-derived (base
color whitened 28/50/70% per level — discrete flat steps, but not hand-picked);
**compact tiers hide hub totems** (the hub hero flows as a column; home keeps its
mobile neuron); hub totems ship **no static no-JS fallback** (empty seat, decoration).
