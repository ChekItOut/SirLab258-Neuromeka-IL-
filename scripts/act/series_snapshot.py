"""Freeze complete archived episodes, then partition by original episode and placement."""

import csv
import hashlib
import json
from pathlib import Path
import random
import shutil
import sys


ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "tmp/act"
DATA_ID = "d8972519492c"
SOURCES = {60: WORK / "runs/left-center-60datasets-d8972519492c-kTX4lgt9",
           150: WORK / "runs/il-150datasets-d8972519492c-ITTZrV34"}
GROUPS = ("left", "center", "right", "left-center", "right-center")
SEED = 0


def read(path):
    return json.loads(path.read_bytes())


def write(path, obj):
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_text(json.dumps(obj, indent=2, allow_nan=False, ensure_ascii=False) + "\n")
    pending.replace(path)


def split(count):
    rng = random.Random(SEED)
    # Three validation episodes per position. Preserve both observed layouts
    # within the last group, with one early and two late validation episodes.
    val = []
    for start in range(0, count, 30):
        if start == 120:
            val += rng.sample(range(120, 130), 1) + rng.sample(range(130, 150), 2)
        else:
            val += rng.sample(range(start, start + 30), 3)
    return {"train": sorted(set(range(count)) - set(val)), "validation": sorted(val)}


def identity(path):
    st = path.stat()
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def freeze(src, dest, expected):
    if identity(src) != expected:
        raise ValueError(f"Archive changed: {src}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise FileExistsError(dest)
    shutil.copyfile(src, dest)
    dest.chmod(0o444)
    if identity(src) != expected or dest.stat().st_size != expected[2] or dest.samefile(src):
        raise ValueError(f"Copy verification failed: {src}")
    return {"source": str(src), "before": expected, "copy": identity(dest)}


def snapshot(root):
    import torch

    if shutil.disk_usage(root).free < 560 * 1024**3:
        raise RuntimeError("Insufficient space for frozen RGB, labels and checkpoint bundles")
    expected = {}
    sources = {}
    raw_files = {}
    for n, source in SOURCES.items():
        original = read(source / "run.json")
        meta = source / "source_manifest.json"
        if (original["dataset_id"] != DATA_ID or original["episodes"]["train"] != list(range(n))
                or hashlib.sha256(meta.read_bytes()).hexdigest() != original["source_manifest_sha256"]):
            raise ValueError(f"Source manifest changed: {meta}")
        saved = torch.load(Path(original["checkpoint"]) / "training_state.pt",
                           weights_only=True, mmap=True, map_location="cpu")
        sources[n] = read(meta)["episodes"]
        files = read(source / "source_files.json")
        dest = root / str(n)
        dest.mkdir()
        for file in ("source_manifest.json", "run.json", "source_files.json"):
            shutil.copyfile(source / file, dest / file)
            (dest / file).chmod(0o444)
        parts = split(n)
        write(dest / "split.json", parts)
        with (dest / "splits.tsv").open("x", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t")
            writer.writerow(["source_episode", "position", "frames", "split", "train_index"])
            for ep, entry in enumerate(sources[n]):
                if entry["episode"] != ep:
                    raise ValueError("Expected contiguous episode IDs")
                for key in ("timing", "hdf5"):
                    name = entry[key]
                    if files[name] != raw_files.setdefault(name, files[name]):
                        raise ValueError("Original snapshots disagree")
                train = ep in parts["train"]
                writer.writerow([ep, GROUPS[ep//30], entry["frames"], "train" if train else "validation",
                                 parts["train"].index(ep) if train else ""])
                src = source / "train/processed_data/capstone_act_rgb" / f"{ep}.h5"
                stat = identity(src)
                if tuple(stat[2:]) != saved["data_files"][src.name]:
                    raise ValueError(f"Processed episode changed: {src}")
                expected[n, ep] = (src, stat)
        print(n, parts, flush=True)
    if sources[150][:60] != sources[60]:
        raise ValueError("The first 60 episodes differ between runs")
    for n in SOURCES:
        dest = root / str(n)
        records = {}
        parts = read(dest / "split.json")
        for ep in range(n):
            if ep >= (0 if n == 60 else 60):
                for key in ("timing", "hdf5"):
                    name = sources[n][ep][key]
                    records[name] = freeze(WORK / "datasets" / DATA_ID / name, root / "raw" / name, raw_files[name])
            src, stat = expected[n, ep]
            local = dest / "processed" / src.name
            records[str(local.relative_to(root))] = freeze(src, local, stat)
            if ep in parts["train"]:
                (dest / "train").mkdir(exist_ok=True)
                (dest / "train" / f"{parts['train'].index(ep)}.h5").symlink_to(local)
            if ep % 10 == 9:
                print(f"Snapshot {n} through {ep}", flush=True)
        if n == 150:
            records.update({k: v for k, v in read(root / "60/files.json").items()
                            if not k.startswith("60/")})
        write(dest / "files.json", records)
        for file in ("split.json", "splits.tsv", "files.json"):
            (dest / file).chmod(0o444)
        print(f"Sealed snapshot {n}", flush=True)


if __name__ == "__main__":
    snapshot(Path(sys.argv[1]).resolve(strict=True))
