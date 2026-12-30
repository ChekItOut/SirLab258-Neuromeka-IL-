"""One writer at a time. Only v1 JSON trials are authoritative, Markdown is disposable."""

from contextlib import contextmanager
from datetime import datetime
from fcntl import LOCK_EX, flock
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

from .experiment_context import digest


def _read(path):
    return json.loads(path.read_bytes())


@contextmanager
def atomic(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=".writing-", delete=False) as stream:
        temp = Path(stream.name)
        try:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(temp, path)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temp.unlink(missing_ok=True)


def _write(path, data):
    with atomic(path) as f:
        f.write((json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.base = self.root / "experiments"

    @contextmanager
    def locked(self):
        self.base.mkdir(exist_ok=True)
        fd = os.open(self.base, os.O_RDONLY | os.O_DIRECTORY)
        try:
            flock(fd, LOCK_EX)
            yield
        finally:
            os.close(fd)

    def path(self, trial_id):
        if not re.fullmatch("[0-9a-f]{32}", trial_id):
            raise ValueError("Invalid trial UUID")
        return self.base / "trials" / (trial_id + ".json")

    def trace_path(self, trial_id):
        self.path(trial_id)
        path = self.base / "traces" / trial_id / "control.npz"
        if path.resolve() != path.absolute():
            raise ValueError("Evaluation trace paths must not contain symlinks")
        return path

    def trials(self):
        rows = []
        for path in (self.base / "trials").glob("*.json"):
            row = _read(path)
            if path != self.path(row["id"]) or row["schema"] != 1:
                raise ValueError(f"Invalid trial file {path}")
            rows.append(row)
        return rows

    def begin(self, row):
        with self.locked():
            path = self.path(row["id"])
            if path.exists():
                raise FileExistsError(path)
            _write(path, row)

    def register(self, row, model, cfg, env):
        # A docs-only commit changes the revision, but not the effective policy setting.
        revisions = {k: {name: value for name, value in ref.items() if name != "sha256"}
                     for k, ref in cfg["code"].items()}
        cfg = dict(cfg, code={k: ref["sha256"] for k, ref in cfg["code"].items()})
        with self.locked():
            for folder, field, data, key in (
                ("models", "model_id", model, model["id"]),
                ("configs", "config_id", cfg, digest(cfg)),
                ("environments", "environment_id", env, digest(env)),
                ("revisions", "revision_id", revisions, digest(revisions)),
            ):
                target = self.base / folder / (key + ".json")
                if not target.exists():
                    _write(target, data)
                else:
                    old = _read(target)
                    if (folder == "models" and old["weights_sha256"] != model["weights_sha256"]
                            or folder != "models" and digest(old) != key):
                        raise ValueError(f"Inconsistent metadata {target}")
                row[field] = key
            _write(self.path(row["id"]), row)

    def stage(self, row):
        with self.locked():
            path = self.path(row["id"])
            if _read(path)["status"] != "running":
                raise ValueError("Trial already staged")
            _write(path, row)
            if row["status"] != "pending":
                self.refresh()

    def score(self, trial_id, result, detail=None):
        if result not in ("S", "F", "N") or result == "F" and not (detail and detail.strip()):
            raise ValueError("Expected S/F/N and a non-empty failure detail for F")
        with self.locked():
            path = self.path(trial_id)
            row = _read(path)
            if (row["id"] != trial_id or row["status"] != "pending"
                    or not row.get("stop_confirmed") or not row.get("resources_released")):
                raise ValueError(f"Not a pending evaluation: {trial_id}")
            trace = self.trace_path(trial_id)
            rows = None
            if result == "N":
                row = {k: row[k] for k in ("id", "schema", "started_at", "ended_at", "model_id",
                        "termination", "controller_error", "stop_confirmed", "command_error", "safety_stop")}
                row.update(status="excluded", result="N")
                _write(path, row)
                self._discard(trace)
            else:
                if sha256(trace.read_bytes()).hexdigest() != row["trace_sha256"]:
                    raise ValueError(f"Missing or corrupt evaluation trace {trace}")
                rows = self.trials()
                number = max((t["number"] for t in rows if t["status"] == "confirmed"
                              and t["model_id"] == row["model_id"]), default=0) + 1
                row.update(status="confirmed", number=number, result=result,
                           detail=detail.strip() if result == "F" else None)
                _write(path, row)
                # Reuse this locked snapshot for rendering instead of rereading every trial.
                next(t for t in rows if t["id"] == trial_id).update(row)
            self.refresh(rows)
            return row

    def edit_detail(self, trial_id, previous, detail):
        """Correct wording only. Check the operator's snapshot after reacquiring the lock."""
        detail = detail.strip()
        if not detail or not detail.isprintable():
            raise ValueError("실패 상세는 비어 있지 않은 한 줄이어야 합니다.")
        with self.locked():
            path = self.path(trial_id)
            row = _read(path)
            if row["id"] != trial_id or row["status"] != "confirmed" or row["result"] != "F":
                raise ValueError("확정된 실패 기록만 정정할 수 있습니다.")
            if row["detail"] != previous:
                raise ValueError("다른 작업에서 실패 상세가 변경됐습니다. 다시 확인해 주세요.")
            if previous == detail:
                return
            row.setdefault("detail_history", []).append({
                "edited_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                "detail": previous,
            })
            row["detail"] = detail
            _write(path, row)
            self.refresh()

    @staticmethod
    def _discard(trace):
        # Never recurse, glob, follow a user-supplied trace path, or touch a debug run.
        trace.unlink(missing_ok=True)
        if trace.parent.is_dir() and not any(trace.parent.iterdir()):
            trace.parent.rmdir()

    def _render(self, rows):
        from .experiment_report import render
        lookup = []
        for folder in ("models", "configs", "environments"):
            lookup.append({p.stem: _read(p) for p in (self.base / folder).glob("*.json")})
        corrections = self.base / "score_adjustments.json"
        text = render(rows, *lookup, adjustments=_read(corrections) if corrections.exists() else ())
        with atomic(self.root / "EXPERIMENT_RECORD.md") as f:
            f.write(text.encode("utf-8"))

    def refresh(self, rows=None):
        """Caller holds the store lock. A reporting failure cannot undo a committed trial."""
        try:
            self._render(self.trials() if rows is None else rows)
        except Exception as error:
            print(f"원본 기록은 보존됨. 보고서 재생성 필요 ({error}). "
                  "python3 -B -m scripts.act.experiment_record rebuild", file=sys.stderr)

    def rebuild(self):
        with self.locked():
            rows = self.trials()
            for row in rows:
                if row["status"] == "excluded" and row.get("result") == "N":
                    self._discard(self.trace_path(row["id"]))
            self._render(rows)
