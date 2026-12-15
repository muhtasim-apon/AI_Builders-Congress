"""Near-duplicate groups and the leak-free split `split_v1.csv`.

Spec 9.4 step 4; statistics.md sec 2.

1. pHash (DCT of a 32x32 grayscale, top-left 8x8 minus DC, median threshold) per processed image.
2. Images whose hashes are within Hamming distance `max_distance` (default 6) are one group
   (union-find, across both datasets), so a near-copy never sits in train AND test.
3. A group holding more than one class is label noise and is excluded (EDA finding 2).
4. Groups are assigned to train/val/test (70/15/15) stratified by (class, source) with a fixed seed.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
from PIL import Image

HASH_SIDE = 32
MAX_DISTANCE = 6
SPLITS = ("train", "val", "test")
FRACTIONS = (0.70, 0.15, 0.15)


def _dct_matrix(n: int) -> npt.NDArray[np.float64]:
    k = np.arange(n)[:, None]
    i = np.arange(n)[None, :]
    m: npt.NDArray[np.float64] = np.cos(np.pi * (2 * i + 1) * k / (2 * n)) * np.sqrt(2.0 / n)
    m[0] /= np.sqrt(2.0)
    return m


_DCT = _dct_matrix(HASH_SIDE)


def phash(image: Image.Image) -> int:
    """64-bit perceptual hash."""
    gray = image.convert("L").resize((HASH_SIDE, HASH_SIDE), Image.Resampling.LANCZOS)
    pixels = np.asarray(gray, dtype=np.float64)
    coeffs = (_DCT @ pixels @ _DCT.T)[:8, :8].flatten()[1:]  # drop DC: brightness-invariant
    bits = coeffs > np.median(coeffs)
    return int(sum(1 << i for i, b in enumerate(bits) if b))


def _popcount(x: npt.NDArray[np.uint64]) -> npt.NDArray[np.int64]:
    # bitwise_count needs numpy >= 2.0 (pinned 2.2)
    return np.bitwise_count(x).astype(np.int64)


def groups(hashes: Sequence[int], max_distance: int = MAX_DISTANCE) -> list[int]:
    """Group id per item: union of all pairs within `max_distance`.

    O(n^2) bit ops, fine for ~10k images.
    """
    if max_distance < 0:
        raise ValueError("max_distance must be >= 0")
    n = len(hashes)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    arr = np.array(hashes, dtype=np.uint64)
    for i in range(n - 1):
        close = np.nonzero(_popcount(arr[i + 1 :] ^ arr[i]) <= max_distance)[0]
        for j in close + i + 1:
            ra, rb = find(i), find(int(j))
            if ra != rb:
                parent[rb] = ra
    roots = [find(i) for i in range(n)]
    renumber = {r: k for k, r in enumerate(dict.fromkeys(roots))}
    return [renumber[r] for r in roots]


@dataclass(frozen=True)
class Item:
    path: str  # processed_rel_path, relative to ml/data/processed/<dataset>/
    dataset: str
    label: str


@dataclass(frozen=True)
class Assigned:
    item: Item
    group: int
    split: str  # train | val | test | excluded


def assign(
    items: Sequence[Item],
    group_ids: Sequence[int],
    seed: int,
    fractions: Sequence[float] = FRACTIONS,
) -> list[Assigned]:
    """Whole groups go to one split. Mixed-label groups are `excluded`. Strata = (label, dataset of
    the group's first member); each stratum's groups are shuffled and cut by cumulative
    image count.
    """
    if len(items) != len(group_ids):
        raise ValueError("items and group_ids differ in length")
    if len(fractions) != 3 or abs(sum(fractions) - 1.0) > 1e-9 or min(fractions) < 0:
        raise ValueError("fractions must be three non-negative numbers summing to 1")
    members: dict[int, list[int]] = defaultdict(list)
    for idx, g in enumerate(group_ids):
        members[g].append(idx)
    split_of: dict[int, str] = {}
    strata: dict[tuple[str, str], list[int]] = defaultdict(list)
    for g, idxs in members.items():
        labels = {items[i].label for i in idxs}
        if len(labels) > 1:
            split_of[g] = "excluded"
            continue
        first = items[idxs[0]]
        strata[(first.label, first.dataset)].append(g)
    rng = np.random.default_rng(seed)
    for key in sorted(strata):
        gs = sorted(strata[key])
        rng.shuffle(gs)
        total = sum(len(members[g]) for g in gs)
        cut1, cut2 = fractions[0] * total, (fractions[0] + fractions[1]) * total
        seen = 0
        for g in gs:
            mid = seen + len(members[g]) / 2  # a group goes where its midpoint falls
            split_of[g] = "train" if mid < cut1 else "val" if mid < cut2 else "test"
            seen += len(members[g])
    return [Assigned(items[i], group_ids[i], split_of[group_ids[i]]) for i in range(len(items))]


FIELDS = ["dataset", "path", "label", "group", "split"]


def write_split(rows: Sequence[Assigned], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow(
                {"dataset": r.item.dataset, "path": r.item.path, "label": r.item.label,
                 "group": r.group, "split": r.split}
            )  # fmt: skip


def read_split(path: Path) -> list[Assigned]:
    with path.open(encoding="utf-8") as fh:
        return [
            Assigned(Item(r["path"], r["dataset"], r["label"]), int(r["group"]), r["split"])
            for r in csv.DictReader(fh)
        ]
