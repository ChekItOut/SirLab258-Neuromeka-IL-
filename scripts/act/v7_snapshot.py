"""Create the v7 split from frozen v3 data and refit the split-dependent FK gate."""

from collections import Counter, defaultdict
import csv
from hashlib import sha256
from itertools import product
from pathlib import Path
import random
import shutil
import sys

from .series_snapshot import DATA_ID, GROUPS, SEED, WORK, identity, read, split, write

V3 = WORK / "act-series-20261224.ZfXtbx6W/snapshot"
STEP0 = WORK / "step0-20261227.HkajEvQg/episodes.csv"
ZONES = ("L", "C", "R", "LC", "RC")


def balanced_split(rows, lengths, previous):
    """Maximize v3 overlap, then match the frame budget, with seeded tie breaking."""
    if len(rows) != 150 or len(lengths) != 150 or previous != split(150):
        raise ValueError("Expected the frozen v3 partition")
    old = set(previous["validation"])
    strata = defaultdict(list)
    for ep, row in enumerate(rows):
        if (int(row["episode"]) != ep or row["group"] != ZONES[ep // 30]
                or row["layout"] != ("A" if ep < 130 else "B")
                or row["split"] != ("heldout" if ep in old else "train")):
            raise ValueError(f"STEP 0 metadata mismatch at episode {ep}")
        strata[row["group"], int(row["proxy_band"])].append(ep)
    keys = list(product(ZONES, (1, 2, 3)))
    if any(len(strata[key]) != 10 for key in keys):
        raise ValueError("Expected ten episodes per STEP 0 proxy stratum")
    rng = random.Random(SEED)
    choices = []
    for key in keys:
        episodes = strata[key]
        options = [ep for ep in episodes if ep in old] or episodes.copy()
        rng.shuffle(options)
        choices.append(options)

    def frames(episodes):
        return sum(lengths[ep] for ep in episodes)

    target = frames(old)
    val = set(min(product(*choices), key=lambda candidate: abs(frames(candidate) - target)))
    train = sorted(set(range(150)) - val)
    if (len(train) != 135 or len(val & old) != 11 or frames(train) // 128 != 1623
            or Counter(rows[ep]["layout"] for ep in val) != {"A": 13, "B": 2}
            or Counter(rows[ep]["prelift"] for ep in val) != {"straight": 13, "+Y": 1, "-Y": 1}):
        raise ValueError("Unexpected v7 validation coverage or update count")
    audit = dict(
        seed=SEED, v3_validation=sorted(old), common_validation=sorted(val & old),
        added_validation=sorted(val - old), removed_validation=sorted(old - val),
        method="One per group and STEP 0 proxy band. Prefer v3 held-out episodes within "
               "each stratum, minimize absolute change in total validation frames, "
               "break ties by seeded candidate order. No model metrics.",
        reason="v3 omitted L2, R3, LC1, RC2 (proxy bands). These are image ranks, "
               "not measured grid positions. Only common_validation is held out for both.",
        v3_validation_frames=target, validation_frames=frames(val), train_frames=frames(train),
        steps_per_epoch=frames(train) // 128,
        validation_layout=dict(Counter(rows[ep]["layout"] for ep in sorted(val))),
        validation_prelift=dict(Counter(rows[ep]["prelift"] for ep in sorted(val))),
        strata=[dict(group=key[0], proxy_band=key[1], episodes=strata[key],
                     validation=next(ep for ep in strata[key] if ep in val),
                     v3_validation=sorted(old.intersection(strata[key]))) for key in keys])
    return {"train": train, "validation": sorted(val)}, audit


def verify_files(root, episodes):
    files = read(root / "150/files.json")
    expected = {item[key] for item in episodes for key in ("hdf5", "timing")}
    expected.update(f"150/processed/{ep}.h5" for ep in range(150))
    if set(files) != expected or len(files) != 450:
        raise ValueError("Incomplete frozen snapshot")
    for name, record in files.items():
        path = (root if name.startswith("150/") else root / "raw") / name
        if identity(path) != record["copy"] or path.stat().st_mode & 0o222:
            raise ValueError(f"Snapshot file changed or writable: {path}")


def snapshot(root):
    from .series_labels import generate

    source = V3 / "150"
    manifest = read(source / "source_manifest.json")
    episodes = manifest["episodes"]
    if manifest["dataset_id"] != DATA_ID or [x["episode"] for x in episodes] != list(range(150)):
        raise ValueError("Unexpected v3 manifest")
    with STEP0.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    parts, audit = balanced_split(rows, [item["frames"] for item in episodes], read(source / "split.json"))
    verify_files(V3, episodes)
    root.mkdir()
    dest = root / "150"
    dest.mkdir()
    (root / "raw").symlink_to(V3 / "raw", target_is_directory=True)
    (dest / "processed").symlink_to(source / "processed", target_is_directory=True)
    (dest / "train").mkdir()
    for name in ("run.json", "files.json", "source_manifest.json", "source_files.json"):
        shutil.copyfile(source / name, dest / name)
        (dest / name).chmod(0o444)
    verify_files(root, episodes)
    with (dest / "splits.tsv").open("x", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow(["source_episode", "position", "frames", "split", "train_index"])
        for ep, item in enumerate(episodes):
            train = ep in parts["train"]
            index = parts["train"].index(ep) if train else ""
            if train:
                (dest / "train" / f"{index}.h5").symlink_to(dest / "processed" / f"{ep}.h5")
            writer.writerow([ep, GROUPS[ep//30], item["frames"], "train" if train else "validation", index])
    audit.update(source_snapshot=str(V3), step0=str(STEP0), step0_sha256=sha256(STEP0.read_bytes()).hexdigest(),
                 reference_roots={"raw": str(V3 / "raw"), "150/processed": str(source / "processed")},
                 verified_readonly_identities=450,
                 source_sha256={name: sha256((source / name).read_bytes()).hexdigest() for name in
                                ("files.json", "source_manifest.json", "split.json")})
    write(dest / "split.json", parts)
    write(dest / "split_audit.json", audit)
    for name in ("split.json", "splits.tsv", "split_audit.json"):
        (dest / name).chmod(0o444)
    print("Balanced validation", parts["validation"], "train frames", audit["train_frames"], flush=True)
    result = generate(dest, root / "raw", dest / "processed", parts["train"], dest / "labels")
    verify_files(root, episodes)
    if any(result[k] != parts[k] for k in parts):
        raise ValueError("FK fit and v7 partition differ")
    print("Split-specific FK labels", result["labels_sha256"], "elapsed", result["elapsed_s"], flush=True)


if __name__ == "__main__":
    snapshot(Path(sys.argv[1]).resolve())
