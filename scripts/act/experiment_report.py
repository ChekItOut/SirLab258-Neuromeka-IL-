"""Render the ACT experiment index from the ledger, without file or device I/O."""

from collections import Counter, defaultdict
from html import escape
from math import isfinite, sqrt
from pathlib import PurePosixPath
import re
from statistics import fmean
from urllib.parse import quote

from .experiment_zones import NUMBERS, REGIONS, ZONE_REGION


MISSING = "—"
OUTCOMES = {"S": "성공", "F": "실패"}


def _text(value):
    if value is None or value == "":
        return MISSING
    # Escape operator-entered notes before adding Markdown links or table syntax.
    text = escape(str(value), quote=False)
    text = re.sub(r"([\\|\[\]*_`~])", r"\\\1", text)
    return "<br>".join(text.splitlines())


def _record(kind, identifier, label):
    return f"[{_text(label)}](experiments/{kind}/{quote(identifier, safe='')}.json)"


def _trace(path):
    if not path:
        return MISSING
    target = PurePosixPath(path)
    if target.is_absolute() or ".." in target.parts:
        return _text(path)
    return f"[Trace]({quote(str(target))})"


def _table(lines, headings, rows):
    lines.append("| " + " | ".join(headings) + " |")
    lines.append("| " + " | ".join("---" for _ in headings) + " |")
    for row in rows:
        lines.append("| " + " | ".join(map(str, row)) + " |")
    lines.append("")


def _wilson(success, total):
    """Two-sided 95% Wilson score interval for a nonempty binomial sample."""
    z = 1.959963984540054
    p = success / total
    denom = 1 + z**2 / total
    center = (p + z**2 / (2 * total)) / denom
    half = z * sqrt((p * (1 - p) + z**2 / (4 * total)) / total) / denom
    return f"{max(0, center - half):.1%}–{min(1, center + half):.1%}"


def _event_rate(rows, key):
    known = [r.get(key) for r in rows if isinstance(r.get(key), bool)]
    n = len(known)
    count = sum(known)
    result = f"{count}/{n} ({count/n:.1%})" if n else MISSING
    if n < len(rows):
        result += f"<br>미확인 {len(rows) - n}회"
    return result


def _counts(rows, adjustments):
    """Adjust a fixed group of successes only. New trials and all failures still count."""
    by_zone = defaultdict(Counter)
    ids = set()
    for trial in rows:
        by_zone[trial["zone"]][trial["result"]] += 1
        ids.add(trial["id"])
    changed = set()
    for entry in adjustments:
        if ids.issuperset(entry["trial_ids"]):
            zone = entry["zone"]
            by_zone[zone]["S"] += entry["successes"] - len(entry["trial_ids"])
            changed.update((zone, ZONE_REGION[zone]))
    return by_zone, changed


def _score(rows, adjustments):
    by_zone, changed = _counts(rows, adjustments)
    n = sum(c.total() for c in by_zone.values())
    s = sum(c["S"] for c in by_zone.values())
    balanced = fmean(c["S"]/c.total() for c in by_zone.values())
    return (f"{s}/{n}", f"{s/n:.1%}", "수동 정정" if changed else _wilson(s, n),
            f"{balanced:.1%}", f"{len(by_zone)}/{len(ZONE_REGION)}",
            _event_rate(rows, "safety_stop"), _event_rate(rows, "command_error"))


def _zones(lines, rows, adjustments):
    counts, changed = _counts(rows, adjustments)
    for zone, tally in list(counts.items()):
        counts[ZONE_REGION[zone]].update(tally)

    def cell(area):
        s = counts[area]["S"]
        n = s + counts[area]["F"]
        if not n:
            return MISSING
        interval = "수동 정정" if area in changed else _wilson(s, n)
        return f"{s}/{n} ({s/n:.1%})<br>{interval}"

    cells = [("대구역 전체", *(cell(region) for region in REGIONS))]
    cells.extend((i, *(cell(f"{region}{i}") for region in REGIONS)) for i in NUMBERS)
    _table(lines, ["번호", *(f"{name} ({code})" for code, (_, name) in REGIONS.items())], cells)


def _number(value):
    return type(value) in (float, int) and isfinite(value)


def _mean(rows, metric):
    values = [(r.get("metrics") or {}).get(metric) for r in rows]
    values = [v for v in values if _number(v)]
    if not values:
        return MISSING
    mean = fmean(values)
    result = f"{mean:.2%}" if metric.endswith("_rate") else f"{mean:,.2f}"
    if len(values) != len(rows):
        result += f" (n={len(values)})"
    return result


_METRIC_TABLES = (
    ("시간과 이동", {
        "task_s": "작업 (s)", "control_s": "제어 (s)", "first_grasp_s": "첫 파지 명령 (s)",
        "first_release_s": "첫 개방 명령 (s)", "hold_s": "파지에서 개방까지 (s)",
        "distance_mm": "TCP 거리 (mm)", "rotation_deg": "TCP 누적 회전 (°)",
        "gripper_transitions": "그리퍼 전환 (회)",
    }),
    ("제어 주기와 지연", {
        "hz": "주파수 (Hz)", "policy_first_ms": "첫 추론 (ms)", "policy_mean_ms": "추론 평균 (ms)",
        "policy_p50_ms": "P50 (ms)", "policy_p95_ms": "P95 (ms)", "policy_p99_ms": "P99 (ms)",
        "policy_max_ms": "최대 (ms)", "overrun_rate": "주기 초과율", "sdk_p95_ms": "SDK P95 (ms)",
    }),
    ("팔의 움직임과 추종 오차", {
        "tracking_rmse_mm": "위치 RMSE (mm)", "tracking_rmse_deg": "회전 RMSE (°)",
        "speed_rms_mm_s": "속력 RMS (mm/s)", "angular_speed_rms_deg_s": "각속력 RMS (°/s)",
        "accel_rms_mm_s2": "가속도 RMS (mm/s²)", "jerk_rms_mm_s3": "저크 RMS (mm/s³)",
        "joint_travel_deg": "관절 이동 (°)", "joint_speed_rms_deg_s": "관절 속도 RMS (°/s)",
    }),
    ("반복 운동과 정체의 간접 지표", {
        "x_reversals": "X 방향 전환 (회)", "y_reversals": "Y 방향 전환 (회)",
        "z_reversals": "Z 방향 전환 (회)", "stationary_s": "저변위 추정 (s)",
    }),
    ("카메라 영상", {
        "cam1_age_p95_ms": "cam1 경과 P95 (ms)", "cam2_age_p95_ms": "cam2 경과 P95 (ms)",
        "cam1_repeat_rate": "cam1 중복률", "cam2_repeat_rate": "cam2 중복률",
    }),
)


def _metrics(lines, groups):
    lines.extend(["## 정량 지표", "",
                  "성공과 실패를 분리해 시도별 수치의 산술평균을 구한다. 백분위수도 시도별 백분위수의 평균이다. "
                  "일부 값이 없으면 유효한 시도 수를 n으로 표시한다. 전부 없으면 —로 표시한다.", "",
                  "제어 시간은 첫 정책 관측 요청부터 마지막 처리까지다. 실제 작업 시간을 확인할 수 없으면 —로 표시한다. "
                  "파지와 개방 시점은 명령 전송 기준이다.", ""])
    split = []
    for label, trials in groups:
        for outcome, name in OUTCOMES.items():
            subset = [r for r in trials if r["result"] == outcome]
            if subset:
                split.append((label, name, subset))
    present = {key for _, _, rows in split for r in rows
               for key, value in (r.get("metrics") or {}).items() if _number(value)}
    present.update(("task_s", "control_s", "distance_mm"))
    for title, columns in _METRIC_TABLES:
        metrics = {k: label for k, label in columns.items() if k in present}
        if not metrics:
            continue
        lines.extend([f"### {title}", ""])
        _table(lines, ["조건", "결과", "횟수", *metrics.values()],
               ((label, name, len(rows), *(_mean(rows, k) for k in metrics))
                for label, name, rows in split))


def _failures(lines, groups):
    lines.extend(["## 실패 원인", "", "실패로 확정한 시도의 원문별 횟수와 해당 조건의 실패 중 비율이다.", ""])
    data = []
    for label, rows in groups:
        reasons = Counter(r.get("detail") for r in rows if r["result"] == "F")
        total = reasons.total()
        for reason, count in reasons.most_common():
            data.append((label, _text(reason) if reason else "미기록", count, f"{count/total:.1%}"))
    if data:
        _table(lines, ["조건", "실패 사유 원문", "횟수", "실패 중 비율"], data)
    else:
        lines.extend(["확정된 실패가 없다.", ""])


def _training(lines, models, model_keys):
    lines.extend(["### 모델별 학습 정보", ""])
    training = []
    settings = []
    for mid, key in model_keys.items():
        model = models[mid]
        dataset = "<br>".join(_text(model[k]) for k in ("dataset_name", "dataset_id") if model.get(k))
        loss = model.get("loss")
        training.append((key, _text(model.get("run")), _text(model.get("training_type")), dataset or MISSING,
                         *(_text(model.get(k)) for k in ("episodes", "frames", "epoch", "step")),
                         f"{loss:.6g}" if _number(loss) else MISSING,
                         _text((model.get("weights_sha256") or "")[:12])))
        params = model.get("training") or {}
        network = model.get("architecture") or {}
        settings.append((key, _text(network.get("policy_class")), _text(network.get("vision_backbone")),
                         *(_text(params.get(k)) for k in ("seed", "batch_size", "optimizer", "lr", "lr_backbone")),
                         _text(model.get("training_mode"))))
    _table(lines, ["모델", "학습 실행", "학습 방식", "데이터셋", "시연", "프레임", "에폭", "스텝", "손실",
                   "가중치 SHA-256 앞 12자리"], training)
    if any(v != MISSING for row in settings for v in row[1:]):
        _table(lines, ["모델", "정책", "백본", "시드", "배치", "옵티마이저", "학습률", "백본 학습률", "실행 방식"], settings)


def render(trials: list[dict], models: dict[str, dict], configs: dict[str, dict],
           environments: dict[str, dict], *, adjustments=()) -> str:
    """Return a deterministic report. Unconfirmed records contribute only to operational counts."""
    official = []
    other = Counter()
    for trial in trials:
        if trial["status"] == "confirmed" and trial.get("result") in OUTCOMES:
            official.append(trial)
        else:
            other[trial["status"]] += 1
    official.sort(key=lambda t: (t["started_at"], t["id"]))
    lines = [
        "# ACT 실험 기록", "",
        "실험 기록을 바탕으로 자동 생성하고 Git으로 관리한다. 다음 집계 때 직접 편집한 내용을 덮어쓴다. "
        "[기록 방법](docs/act/experiment-record.md) · [지표 정의](docs/act/experiment-metrics.md)", "",
        f"공식 시도 **{len(official)}회** · 성공 **{sum(t['result'] == 'S' for t in official)}회** · "
        f"실패 **{sum(t['result'] == 'F' for t in official)}회**", "",
        f"집계 제외 건수 · N {other['excluded']} · 판정 대기 {other['pending']} · 실행 중 {other['running']} · "
        f"중단 {other['aborted']} · 오류 {other['error']}", "",
    ]
    if not official:
        lines.extend(["아직 성공 또는 실패로 확정한 실험이 없다.", ""])
    by_model = defaultdict(list)
    by_condition = defaultdict(list)
    for trial in official:
        by_model[trial["model_id"]].append(trial)
        by_condition[trial["model_id"], trial["config_id"], trial["environment_id"]].append(trial)
    model_keys = {mid: f"M{i}" for i, mid in enumerate(by_model, 1)}
    config_keys = {cid: f"I{i}" for i, cid in enumerate(dict.fromkeys(k[1] for k in by_condition), 1)}
    env_keys = {eid: f"E{i}" for i, eid in enumerate(dict.fromkeys(k[2] for k in by_condition), 1)}

    def condition(mid, cid, eid):
        return f"{model_keys[mid]} · {config_keys[cid]} · {env_keys[eid]}"

    def model_label(mid):
        return _record("models", mid, model_keys[mid]) + " " + _text(models[mid]["name"])

    groups = [(condition(*ids), rows) for ids, rows in by_condition.items()]
    if adjustments:
        indexed = {r["id"]: r for r in official}
        used = set()
        notes = []
        for item in adjustments:
            ids = item["trial_ids"]
            zone, count = item["zone"], item["successes"]
            if (not ids or len(set(ids)) != len(ids) or used.intersection(ids)
                    or type(count) is not int or count < 1 or zone not in ZONE_REGION):
                raise ValueError("Invalid or overlapping success adjustment")
            used.update(ids)
            key = tuple(item[k] for k in ("model_id", "config_id", "environment_id"))
            if any(i not in indexed or indexed[i]["result"] != "S" or indexed[i]["zone"] != zone
                   or tuple(indexed[i][k] for k in ("model_id", "config_id", "environment_id")) != key
                   for i in ids):
                raise ValueError("Score adjustment no longer matches the source trials")
            notes.append(f"{model_keys[key[0]]} {zone} {len(ids)}/{len(ids)} → {count}/{count}")
        lines.extend(["[사용자 정정 내역](experiments/score_adjustments.json) · " + " · ".join(notes), "",
                      "모델·조건·구역별 성공률에 정정값을 반영했다. 정정한 집계에는 신뢰구간을 표시하지 않는다. "
                      "상단 시도 수와 안전·정량 지표, 개별 기록은 원본 기준이다.", ""])
    lines.extend([
        "[모델 비교](#모델-비교) · [실험 조건](#실험-조건) · [구역별 성적](#구역별-성적) · "
        "[정량 지표](#정량-지표) · [실패 원인](#실패-원인) · [개별 실험](#개별-실험)", "",
        "## 모델 비교", "",
        "전체 성공률은 확정한 시도 중 성공 비율이다. 균등 평균은 실험한 세부 구역의 성공률을 같은 비중으로 평균한다. "
        "구역 수와 실험 조건이 다르면 비교에 주의한다. Wilson 95% 신뢰구간은 시도가 서로 독립이라고 가정한다. "
        "균등 평균에는 적용하지 않는다.", "",
        "안전 정지와 명령 오류는 각각 발생 횟수와 확인 가능한 시도 수로 발생률을 구한다. "
        "미확인은 해당 발생률 계산에서 제외한다.", "",
    ])
    scores = ["성공/시도", "전체 성공률", "95% 신뢰구간", "균등 평균", "구역 수", "안전 정지", "명령 오류"]
    _table(lines, ["모델", "에폭", *scores],
           ((model_label(mid), _text(models[mid].get("epoch")), *_score(rows, adjustments)) for mid, rows in by_model.items()))
    lines.extend(["### 체크포인트와 추론 설정 및 환경별 비교", ""])
    _table(lines, ["모델 · 추론 · 환경", *scores], ((label, *_score(rows, adjustments)) for label, rows in groups))
    lines.extend(["## 실험 조건", "", "표의 M은 모델과 체크포인트, I는 추론 설정, E는 실험 환경을 가리킨다. "
                  "각 링크에서 원본 JSON을 확인할 수 있다.", ""])
    _training(lines, models, model_keys)
    lines.extend(["### 추론 설정", ""])
    _table(lines, ["설정", "모드", "앙상블 계수", "청크", "실행 스텝", "속도 비율", "가속 비율",
                   "제한 (s)", "주기 (s)", "프로토콜"],
           ((_record("configs", cid, key), *(_text(configs[cid].get(k)) for k in (
               "mode", "coeff", "chunk_size", "n_action_steps", "vel_ratio", "acc_ratio",
               "duration_s", "control_dt_s", "protocol"))) for cid, key in config_keys.items()))
    lines.extend(["### 실험 환경", ""])
    _table(lines, ["환경", "배치", "바구니", "내용물"],
           ((_record("environments", eid, key), *(_text(environments[eid].get(k))
                                                 for k in ("layout", "basket", "contents")))
            for eid, key in env_keys.items()))
    lines.extend(["## 구역별 성적", "", "각 칸은 성공/시도 (성공률)와 Wilson 95% 신뢰구간이다. "
                  "—는 시도하지 않은 구역이다. LC와 RC는 각각 왼쪽과 가운데 사이, 가운데와 오른쪽 사이를 뜻한다.", ""])
    # Include the marginal score for a model only when it covers multiple conditions.
    n_conditions = Counter(mid for mid, _, _ in by_condition)
    summary = [(f"{model_keys[mid]} 전체", rows) for mid, rows in by_model.items() if n_conditions[mid] > 1]
    for label, rows in summary + groups:
        lines.extend([f"### {label}", ""])
        _zones(lines, rows, adjustments)
    _metrics(lines, summary + groups)
    _failures(lines, summary + groups)
    lines.extend(["## 개별 실험", "", "모델별 실험 번호를 누르면 해당 실험의 전체 기록을 볼 수 있다. "
                  "안전 정지와 명령 오류의 —는 미확인을 뜻한다.", ""])
    data = []
    for r in official:
        metrics = r.get("metrics") or {}
        times = [f"{metrics[k]:,.2f}" if _number(metrics.get(k)) else MISSING
                 for k in ("task_s", "control_s", "distance_mm")]
        flags = [{True: "발생", False: "없음"}.get(r.get(k), MISSING) for k in ("safety_stop", "command_error")]
        data.append((_record("trials", r["id"], f"{model_keys[r['model_id']]} Trial {r['number']:03d}"),
                     _text(r["started_at"]), f"{config_keys[r['config_id']]} · {env_keys[r['environment_id']]}",
                     _text(r["zone"]), OUTCOMES[r["result"]], _text(r.get("detail")), *times,
                     " / ".join(flags), _text(r.get("termination")), _trace(r.get("trace"))))
    _table(lines, ["번호", "시작 시각", "추론 · 환경", "구역", "결과", "상세", "작업 (s)", "제어 (s)",
                   "거리 (mm)", "안전 정지 / 명령 오류", "종료", "Trace"], data)
    return "\n".join(lines)
