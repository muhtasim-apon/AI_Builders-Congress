import numpy as np
import pytest
from PIL import Image

from cg_ml.data.split import Item, assign, groups, phash, read_split, write_split


def noise(seed: int, size=(64, 64)) -> Image.Image:
    rng = np.random.default_rng(seed)
    return Image.fromarray(rng.integers(0, 256, (*size, 3), dtype=np.uint8))


def test_phash_stable_under_resize_and_brightness_but_differs_between_images():
    a = noise(1, (128, 128))
    assert phash(a) == phash(a.copy())
    small = a.resize((96, 96))
    assert bin(phash(a) ^ phash(small)).count("1") <= 6
    bright = Image.fromarray(np.clip(np.asarray(a, dtype=np.int16) + 20, 0, 255).astype(np.uint8))
    assert bin(phash(a) ^ phash(bright)).count("1") <= 6
    assert bin(phash(a) ^ phash(noise(2, (128, 128)))).count("1") > 6


def test_groups_are_transitive_and_respect_distance():
    # 0b0, 0b111 (3 bits from 0), 0b111111 (3 from previous, 6 from first), far away
    hashes = [0, 0b111, 0b111111, (1 << 64) - 1]
    assert groups(hashes, max_distance=3)[:3] == [0, 0, 0]
    ids = groups(hashes, max_distance=3)
    assert ids[3] != ids[0]
    assert len(set(groups(hashes, max_distance=0))) == 4


def test_groups_rejects_negative_distance_and_handles_empty():
    with pytest.raises(ValueError):
        groups([1, 2], max_distance=-1)
    assert groups([]) == []


def _items(n_per: int, labels=("a", "b"), datasets=("D1", "D2")):
    out = []
    for lab in labels:
        for ds in datasets:
            out += [Item(f"{lab}/{ds}_{i}.jpg", ds, lab) for i in range(n_per)]
    return out


def test_assign_keeps_groups_together_and_hits_fractions():
    items = _items(100)
    gids = [i // 2 for i in range(len(items))]  # pairs of near-duplicates
    rows = assign(items, gids, seed=0)
    by_group = {}
    for r in rows:
        by_group.setdefault(r.group, set()).add(r.split)
    assert all(len(s) == 1 for s in by_group.values())
    counts = {s: sum(r.split == s for r in rows) for s in ("train", "val", "test")}
    assert (
        260 <= counts["train"] <= 300 and 40 <= counts["val"] <= 80 and 40 <= counts["test"] <= 80
    )


def test_assign_excludes_mixed_label_groups_and_is_deterministic():
    items = [Item("x1", "D1", "a"), Item("x2", "D1", "b"), *_items(10)]
    gids = [0, 0, *range(1, 41)]
    rows = assign(items, gids, seed=7)
    assert rows[0].split == rows[1].split == "excluded"
    assert [r.split for r in rows] == [r.split for r in assign(items, gids, seed=7)]
    assert [r.split for r in rows] != [r.split for r in assign(items, gids, seed=8)]


def test_assign_validates_inputs():
    with pytest.raises(ValueError):
        assign([Item("p", "D1", "a")], [0, 1], seed=0)
    with pytest.raises(ValueError):
        assign([Item("p", "D1", "a")], [0], seed=0, fractions=(0.5, 0.5, 0.5))


def test_split_csv_round_trip(tmp_path):
    rows = assign(_items(5), list(range(20)), seed=1)
    write_split(rows, tmp_path / "s.csv")
    assert read_split(tmp_path / "s.csv") == rows
