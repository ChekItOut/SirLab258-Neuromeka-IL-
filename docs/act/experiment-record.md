# ACT 실물 정량 평가 운영법

[전체 결과](../../EXPERIMENT_RECORD.md) · [평가 지표](experiment-metrics.md) · [실험 레지스트리](experiment_registry.md)

`field-v1`은 새로 `--experiment`를 지정한 실행부터 집계한다. 기존 가중치도 평가할 수 있다. 과거 Trace, 데이터셋, 학습 Run에서 성적이나 시도 수를 가져오지 않는다. 이전 모델의 학습 정보는 모델을 식별할 때만 읽는다.

## 기본 실물 추론 명령어

실물 추론 명령어는 기본적으로 **Temporal Ensembling(계수 0.01)과 정량 평가 기록**을 함께 안내한다. 속도 비율은 0.10, 제한 시간은 70초다. 아래는 `left-center-60datasets-v4` epoch 120 기준이며 다른 모델을 요청하면 해당 체크포인트로 `CKPT`를 바꾼다. 실행 전 [현장 준비 사항](../project/act.md#현장-실행-전)을 확인한다.

```bash
cd /home/sirlab2/minseo/capstone_act
source scripts/act/workspace.sh

CKPT="$ACT_WORK/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/left-center-60datasets-v4"

act_check_commit &&
PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src" \
.venv_deploy/bin/python -B -m scripts.act.infer_temporal "$CKPT" \
  --vel-ratio 0.10 --duration 70 --experiment
```

기본 명령은 실행 전에 구역을 묻고 Trace 경로를 자동으로 만든다. 구역이 이미 정해졌으면 마지막 줄에 `--zone L5`처럼 추가한다.

`scripts.act.infer_temporal`과 `scripts.act.infer`는 승인 검사 후 체크포인트의 가중치 이름으로 필요한 모듈을 자동 구성한다. V8-a와 V8-b는 위 명령의 `CKPT`만 교체한다. 기존 보조 학습 전용 명령 `scripts.act.infer_guided`와 누적 옵션 `--temporal`도 유지한다.

### 실험 환경 지정

환경을 구분하려면 첫 실행 전에 같은 터미널에서 아래 예시값을 실제 배치와 내용물에 맞춰 설정한다. 이후에는 조건이 바뀔 때만 변경한다. 생략하면 해당 값이 `unknown`으로 기록된다. 카메라 시리얼은 설정에서 가져오며, 장비의 물리적 위치나 물체를 영상으로 판별하지 않는다.

```bash
export ACT_LAYOUT_ID="shelf-desk-01"
export ACT_BASKET_ID="basket-01"
export ACT_CONTENTS="tools-set-A"
```

### 앙상블 미적용 비교 실험

Temporal Ensembling을 끄고 비교할 때는 위에서 `scripts.act.infer_temporal`을 `scripts.act.infer`로 바꾸거나 같은 셸에서 다음 단축 명령을 쓴다.

```bash
./scripts/bin/act infer "$CKPT" --vel-ratio 0.10 --duration 70 --experiment --zone l5
```

## 구역 입력과 결과 판정

구역을 생략하면 모델 로드와 장비 초기화 전에 입력한다. 번호는 각 구역에서 선반 뒤쪽 왼쪽이 1, 앞쪽 오른쪽이 9다. `lc5`는 `LC5`로 저장한다. 실행 명령 끝에 `--zone LC5` 또는 `--zone RC5`를 붙여도 된다. 구역은 정책 입력, 카메라 선택, 제어 설정에 쓰지 않는다.

| 위치 | 구역 코드 | 저장되는 basket_position |
|---|---|---|
| 왼쪽 | L1–L9 | `left` |
| 왼쪽과 가운데 사이 | LC1–LC9 | `left-center` |
| 가운데 | C1–C9 | `center` |
| 가운데와 오른쪽 사이 | RC1–RC9 | `right-center` |
| 오른쪽 | R1–R9 | `right` |

`--basket-position`은 자동으로 결정된다. 함께 지정할 경우 표와 일치해야 한다.

```text
                          선반 뒤
L1 L2 L3   LC1 LC2 LC3   C1 C2 C3   RC1 RC2 RC3   R1 R2 R3
L4 L5 L6   LC4 LC5 LC6   C4 C5 C6   RC4 RC5 RC6   R4 R5 R6
L7 L8 L9   LC7 LC8 LC9   C7 C8 C9   RC7 RC8 RC9   R7 R8 R9
                          선반 앞
```

유효한 구역을 입력하면 실행 UUID를 발급한다. 화면의 모델, 구역, 추론 방식과 실험 환경을 확인한다. 기존 Home 및 Mark7 개방 준비, 터미널의 2로 ARM, 0·q·Ctrl+C로 DISARM하는 절차를 그대로 쓴다. 자동 ARM이나 추가 Home·그리퍼 명령은 없다. 기존 장비 잠금과 정지 경로를 따른다.

결과는 **정지 확인, 제어 스레드 종료, 터미널 복원, 시리얼·카메라·SDK와 장비 잠금 해제, Trace 저장 이후**에 묻는다. 실행 중에는 채점하지 않는다. 다음은 가상 입력 예시다.

```text
바구니 구역 [L1–L9 / LC1–LC9 / C1–C9 / RC1–RC9 / R1–R9] > lc5
…
결과 [S 성공 / F 실패 / N 평가 제외·Trace 삭제] > f
실패 상세 (한 줄) > 목표 위치에서 미개방
실패 상세 확인  목표 위치에서 미개방
[Enter 저장 / ↑ 불러와 수정 / 새 문장 입력] >
Trial 001  LC5  F  experiments/traces/<UUID>/control.npz
```

| 선택 또는 상태 | 처리 |
|---|---|
| S | 성공으로 확정하고 Trace를 보존한다. |
| F | 실패 상세 한 줄을 쓰고 Enter를 누르면 저장할 문장이 보인다. 확인 후 빈 입력에서 Enter를 한 번 더 눌러 확정한다. ↑로 직전 문장을 불러와 편집하거나 한 줄을 새로 쓰면 다시 확인한다. |
| N | 준비 오류 등 무효 시도에 쓴다. 해당 UUID의 정량 NPZ와 빈 전용 폴더만 제거한다. UUID, 스키마, 모델 ID, 시작·종료 일시, 기술적 종료 상태와 오류, 정지 확인 및 정지·명령 오류 플래그만 남긴다. 공유 메타데이터는 유지한다. |
| 결과 입력부터 상세 확인까지 EOF·Ctrl+C | `pending`으로 NPZ와 기록을 보존한다. 재개 명령을 출력한다. 구역 입력 중 중단하면 아직 실행 기록이 없다. |
| 제어 오류 | 정책 관측이 있고 정지와 장비 해제가 확인되면 F 등 사람 판정이 가능하다. 원래 오류와 비정상 종료 코드는 보존한다. |
| 시작 전 취소·관측 없음 | `aborted` 또는 `error`로만 남긴다. |
| 정지 미확인·장비 해제 오류 | `error`로 기술적 이력만 남긴다. 대량 내보내기나 채점 대기를 하지 않는다. 기존 정지 오류를 우선 보고한다. |

S와 F만 모델별로 확정 순서에 따라 001부터 번호를 받는다. 명령 거절, 정지 요청, 제한 시간 종료를 자동으로 성공 또는 실패 처리하지 않는다. 연구 비교에서는 성공의 물리적 기준과 무효 사유를 미리 정하고 같은 조건에서 동일하게 적용한다. N과 미판정·오류의 수를 함께 검토해 선택 편향을 점검한다.

기존 디버깅에는 `--experiment`를 생략하고 원래의 `--trace PATH --basket-position left`와 필요에 따라 `--trace-policy-inputs`, `--trace-controller-state`를 사용한다. 정량 모드에서 이 세 옵션과의 혼용은 시작 전에 거부한다. 별도 파일이 남거나 N으로 기존 진단 자료를 지우는 상황을 방지한다.

## 구역별 성공 집계 정정

[집계 정정 내역](../../experiments/score_adjustments.json)은 사용자 지정 성공 횟수와 대상 원본 성공 시도의 ID를 함께 보관한다. 모델·추론 조건·환경·구역이 일치하는 해당 묶음의 성공 수에만 적용한다. 이후 시도와 모든 실패는 그대로 더한다. 보고서의 모델·조건·구역별 성공률에는 정정을 표시하며, 정정 집계의 신뢰구간은 생략한다. 개별 시도, 안전 이벤트, 정량 지표, 평가 제외 및 상단 원본 시도 수는 유지한다.

## 실패 사유 정정

프로젝트 루트에서 다음 명령을 실행한다. 로봇과 연결하지 않는다.

```bash
python3 -B -m scripts.act.experiment_record edit-detail
```

목록 맨 앞 번호를 선택한다. 모델별 Trial 번호와 구분한다. UUID를 알면 명령 끝에 32자리 ID를 붙여 바로 열 수 있다. 현재 문장에서 ↑를 누르면 좌우 화살표와 백스페이스로 고칠 수 있다. 한 줄 전체를 새로 입력해도 된다. 수정문을 Enter로 제출하고 다시 표시된 문장을 확인한 뒤 빈 입력에서 Enter로 저장한다. 문장을 바꾸기 전에 Enter를 누르거나 입력 중 Ctrl+C를 누르면 원문이 유지된다. ↑ 안내가 없는 터미널에서는 한 줄을 다시 입력한다.

확정된 F의 `detail`만 정정한다. 이전 문장과 정정 시각은 같은 JSON의 `detail_history`에 남는다. 다른 작업에서 문장을 먼저 변경하면 저장을 거부한다. 판정·시도 번호·측정값·Trace는 유지하고 보고서의 실패 원인과 개별 실험 표를 다시 만든다. Markdown만 고치면 다음 집계에서 원본 문구로 돌아간다.

## 원본과 복구

[저장소](../../scripts/act/experiment_store.py)는 `experiments/` 아래 JSON을 원본으로 쓴다. [보고서](../../scripts/act/experiment_report.py)는 이를 읽어 프로젝트 루트의 `EXPERIMENT_RECORD.md`를 다시 만든다. 수동 편집은 다음 갱신에서 사라진다. 표의 M·I·E는 표시용 번호이며 장기 식별에는 원본 ID를 사용한다.

| 경로 | 내용 |
|---|---|
| `models/<model_id>.json` | 가중치 전체 SHA-256, 학습 Run, 누적 Epoch·Step, 체크포인트, 학습 방식·부모, 데이터셋·시연·프레임, 학습 설정·손실·아키텍처 및 학습 버전 중 확인한 값 |
| `configs/<config_id>.json` | 프로토콜, 기본/Temporal, 계수, 청크·실행 스텝, 속도·가속 비율, 주기·제한 시간, Home·TCP 제한·RPC·정지 설정, 전처리와 입력 형상, YAML·정규화 통계·Mark7 프리셋·관련 소스 해시, 패키지 버전 |
| `environments/<environment_id>.json` | 로봇·카메라 설치 배치 ID, 바구니 및 내용물 조건, 카메라 시리얼과 RGB 설정, 로봇·그리퍼 종류 |
| `revisions/<revision_id>.json` | 프로젝트와 Neuromeka IL의 Git 커밋 및 관련 파일의 변경 상태 |
| `trials/<UUID>.json` | 상태, 위 ID 참조, 실제 체크포인트 경로, 구역, 초기 실측 TCP·관절, 시작·종료 현지 시각과 단조 시각, 종료 원인·오류, GA12 드라이브 검사 적용 여부, 정지·CAT2 요청·정리 결과, 판정, 지표와 NPZ 상대 경로·크기·SHA-256 |
| `traces/<UUID>/control.npz` | 해당 시도의 정량 배열. Git 제외 대상이며 별도 백업이 필요하다. |

[모델 식별](../../scripts/act/experiment_model.py)은 가중치 해시와 학습 Run, Epoch, Step을 묶는다. 심볼릭 링크는 실경로를 사용한다. 독립 복사본은 알려진 Run에서 크기와 일부 바이트로 후보를 좁힌 뒤 전체 해시와 가능한 Epoch·Step을 대조한다. 일치 후보가 여럿이거나 출처가 모순되면 경로별로 분리하고 경고한다. 출처가 전혀 없는 경우 확인 가능한 해시와 Epoch·Step으로만 묶으므로 같은 바이트의 독립 학습은 구분할 수 없다. 누락된 학습 정보는 미상으로 둔다. [추론 설정](../../scripts/act/experiment_context.py)은 파일 내용이 바뀌면 보수적으로 분리한다. 문서만 바뀐 커밋은 동일 조건으로 묶고 커밋 이력은 따로 남긴다. 알 수 없는 환경을 같은 `unknown`으로 묶으면 물리적 차이는 복원할 수 없다.

```bash
python3 -B -m scripts.act.experiment_record pending
python3 -B -m scripts.act.experiment_record score "<UUID>"
python3 -B -m scripts.act.experiment_record rebuild
```

`<UUID>` 부분을 목록의 32자리 ID로 바꾼다. 이 세 명령은 로봇 모듈을 로드하지 않는다. `pending`은 미판정, 실행 중, 오류를 보여 준다. `score`는 정지가 확인되고 리소스가 해제된 미판정 건만 받으며 S/F 확정 시 NPZ 해시를 검사한다. `rebuild`는 N 처리 중 중단되어 남은 해당 전용 NPZ 삭제를 재시도하고 보고서를 재생성한다. 보고서 생성에 실패해도 확정된 JSON은 유지된다. 표시된 실행 중·미판정 수는 가장 최근 생성 시점의 값이다.

동일 로컬 파일시스템에서 디렉터리 `flock`으로 등록·채점·재생성을 직렬화하고, 같은 디렉터리에 임시 파일을 쓴 후 `fsync`와 원자적 교체를 한다. 입력 대기와 제어 루프 동안 기록 잠금을 잡지 않는다. JSON과 Markdown을 함께 Git으로 관리하고 NPZ는 별도 동기화한다. Git만 복원하면 표는 재생성할 수 있지만 NPZ 링크는 로컬 파일이 있어야 열린다. 독립된 여러 PC에서 같은 번호를 발급한 뒤 Git으로 병합하는 경우는 이 잠금이 조정하지 못한다.

제어 중에는 프레임과 현재 Action을 메모리에서만 보존한다. 강제 종료·전원 차단 시 `running`만 남거나 저장 도중의 파일이 남을 수 있다. `running`은 실제 장비 상태의 증거가 아니다. 강제 종료 후 해당 기록을 임의로 채점하지 않는다. 저장 장치 오류 시 진행 중인 Trace는 유실될 수 있다.

## 수치 Trace 형식

[변환기](../../scripts/act/experiment_trace.py)는 정책 행과 감속 정지 행을 원래 순서대로 저장한다. N행에서 미완성인 마지막 행도 유지한다. `np.load(path, allow_pickle=False)`로 읽는다. 실수 결측은 NaN, 상태·인덱스 결측은 -1, SDK 코드 결측은 int64 최솟값이다. 별도 표시가 없는 시각은 호스트 단조 시계의 초 단위다.

| 배열 | 자료형·형상 | 해석 |
|---|---|---|
| `phase` | uint8 N | 정책 0, 감속 정지 1 |
| `observation_requested_host_s`, `observation_host_s` | float64 N | 로봇 관측 요청과 반환 |
| `policy_started_host_s`, `policy_finished_host_s` | float64 N | 정책 래퍼 호출 구간 |
| `sdk_sent_host_s`, `sdk_reply_host_s` | float64 N | 팔 MoveTeleL 호출과 반환 |
| `processing_end_s`, `gripper_sent_s` | float64 N | 그리퍼 처리 종료와 실제 쓰기 완료. 감속 정지의 처리 종료는 SDK 반환 시각 |
| `observed_tcp_mm_deg`, `observed_tcp_velocity_mm_deg_s`, `sdk_target_tcp_mm_deg` | float64 N×6 | 실측 XYZ·RPY, SDK 속도, 최종 목표. mm, 도 및 각각의 초당 값 |
| `observed_q_deg`, `observed_qdot_deg_s` | float64 N×6 | 실측 관절각과 속도. 도, 도/s |
| `latest_raw_action`, `ensembled_raw_action` | float32 N×10 | 위치 3, 회전 6D, 그리퍼 원점수 1. 기본은 현재 소비 슬롯만, Temporal은 최신 청크 0번과 앙상블 결과를 각각 기록 |
| `chunk_start`, `action_slot`, `temporal_ensemble_count` | int8 N, int32 N, int32 N | 새 청크, 소비 인덱스, 중첩 수. 중첩 수는 Temporal 전용 |
| `gripper_command`, `gripper_error` | int8 N, uint8 N | 최종 명령 0 닫힘·1 열림, 쓰기 예외가 관측되면 1. 같은 명령은 실제 전송을 생략할 수 있다. |
| `sdk_acknowledged`, `sdk_code` | int8 N, int64 N | ACK 확인 1, 송신 시도 후 미확인 0, 미시도 -1. 숫자로 변환되는 응답 코드만 보존 |
| `observed_op_state`, `send_op_state`, `observed_locked_joint` | int32 N | 실측·송신 직전 운전 상태와 관절 잠금 정보 |
| `camera_frame_number`, `camera_received_s`, `camera_source_ms` | int64 N×2, float64 N×2, float64 N×2 | cam1·cam2 순서. 프레임 번호, 호스트 수신 시각, 장치 원본 시각(ms) |
| `camera_domain`, `camera_domain_names` | int16 N×2, Unicode 1차원 | 장치 시각 도메인의 색인과 이름 사전 |

원점수는 디코딩 전 값이다. 기본은 해당 슬롯, Temporal은 앙상블 후 점수에 기존 코드의 0~1 클리핑과 반올림이 적용된다. 개방 명령은 실제 개방이나 파지 성공을 증명하지 않는다. 이미지·Depth·전체 청크·특징·정규화 영상 Tensor·추가 주기적 SDK 조회는 생략한다. 제어 중 별도의 GPU→CPU 복사나 압축, 파일 출력은 하지 않는다. Tensor 뷰가 원래 GPU 저장 공간을 해제까지 참조할 수 있고, 소량의 Python 처리와 메모리 사용은 추가된다. 현장 실시간 지연은 실물에서 별도로 검증해야 한다.

## 용량 검증

[용량 진단](../../tools/diagnostics/act_experiment_size.py)은 지정한 과거 상세 Trace를 메모리에서만 압축·복원하고 배열 일치를 검사한다. 실험 결과를 읽어 집계하거나 저장소에 등록하는 경로가 없다.

```bash
.venv_deploy/bin/python -B -m tools.diagnostics.act_experiment_size --synthetic \
  tmp/act/field-infer-lc60-v4-temporal.{ki7P0dy2,TIbEYF7q,dnflqcU7,THA8Fx2B}/action-tcp.json
```

기존 4건의 정책 행 수는 차례로 2,092·2,091·2,091·2,089개이며 NPZ는 596,994·594,365·601,037·607,475바이트였다. 이전 형식에서 처리 종료, 실제 그리퍼 전송 등 미기록 열은 결측으로 보존했다. 합성 시험은 70초 × 30Hz와 감속 6행에 무작위 실수 벡터와 시각을 채웠다. 드문 전송 이벤트까지 매 행 채운 용량 시험이며 실제 운동을 모사하지 않는다.

| NPZ 기준 | MiB/회 | 1,000회 GiB | 3,000회 GiB | 5,000회 GiB | 10,000회 GiB |
|---|---:|---:|---:|---:|---:|
| 기존 Temporal 4건 평균 | 0.5722 | 0.559 | 1.676 | 2.794 | 5.588 |
| 합성 Temporal | 0.7559 | 0.738 | 2.214 | 3.691 | 7.382 |
| 합성 기본 ACT | 0.6810 | 0.665 | 1.995 | 3.325 | 6.650 |

각 열은 해당 평균 또는 합성 크기의 단순 배수다. JSON, Markdown, 파일시스템 블록, Git 이력, 백업은 별도다. 실제 크기는 실행 시간과 값의 압축률에 따라 달라지며 1 MiB에서 잘라내지 않는다. 별도 임시 저장소의 합성 Trial 10,000건으로 보고서를 한 차례 재생성했을 때 0.96초, 2,802,904바이트였고 Trace 링크 10,000개를 확인했다. 이 수치는 이 PC의 단일 실행 관측값이다.
