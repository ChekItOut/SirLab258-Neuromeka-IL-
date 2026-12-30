# ACT 39회 실물 평가의 단계별 근거표

2026-12-26 KST · [진단과 권장 실험](act-review-20261226.md) · [공식 판정과 실패 원문](../../EXPERIMENT_RECORD.md) · [수치 기록 형식](experiment-record.md) · [분할표](../../tmp/act/act-series-20261224.ZfXtbx6W/snapshot/150/splits.tsv)

이 표는 당시 39회에 대한 분석 사본이다. 자동 갱신되는 공식 결과는 원본 보고서를 따른다. 각 번호는 해당 모델 내 번호이며 번호와 파형은 각각 원본 JSON과 수치 NPZ로 연결한다. NPZ는 Git에 포함되지 않는다.

- 진입은 실측 TCP X가 처음 750 mm 이상인 행에서 Y가 가장 가까운 학습 시연군이다. L·LC·C·RC·R 기준은 +335.27, +139.91, −57.65, −211.78, −418.62 mm다. LC와 RC는 가운데와의 중간 위치다. 실제 손잡이 중심으로부터의 오차를 재지 않았다.
- 닫기와 열기는 첫 닫기와 이후 첫 열기 **전송** 시각이다. 재닫기는 그 뒤 전송이다. 최초 열림 초기화는 제외하고 제어 시작 기준 초로 표시한다. 닫기 Y는 같은 행의 관측값이다. 10 mm 이탈은 같은 행의 관측 TCP와 3차원 직선거리가 처음 10 mm 이상 벌어질 때까지의 초다.
- 1초 이동은 해당 관측 시각으로부터 1초 이상인 첫 행과 닫기 행 사이 XYZ 순변위의 크기다. 실측과 목표를 따로 쟀다. 책상 거리는 닫은 뒤 관측 XYZ와 135개 훈련 시연의 첫 열기 관측 XYZ 사이 최단 거리다. 회전과 물체는 포함하지 않는다. 모두 mm 단위다.
- 종료는 제어 시간이다. †는 시간 제한, 나머지는 작업자 중단이다. —는 미도달·미전송으로 이후 결과를 알 수 없다. S/F는 그대로 유지했다. 모든 수치는 감속 정지 전 정책 행에서 계산했다.

## left-center-60datasets-v5

| 번호 | 배치 | 판정 | 진입 | 닫기 s | 닫기 Y | 10 mm 이탈 s | 1초 실측 | 1초 목표 | 책상 거리 | 열기 s | 재닫기 s | 종료 s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| [001](../../experiments/trials/8e24ffeeb6224696b17f9464a2cefaf6.json) · [파형](../../experiments/traces/8e24ffeeb6224696b17f9464a2cefaf6/control.npz) | L4 | F | L | 13.2 | 378.3 | 0.60 | 38.2 | 43.4 | 9.0 | — | — | 62.5 |
| [002](../../experiments/trials/89cf78d846dd4fa78359cfe701170088.json) · [파형](../../experiments/traces/89cf78d846dd4fa78359cfe701170088/control.npz) | L4 | S | L | 13.2 | 377.4 | 1.37 | 9.4 | 8.2 | 1.7 | 39.0 | — | 48.1 |
| [003](../../experiments/trials/fefac9131145463484bbb12c9c1d358e.json) · [파형](../../experiments/traces/fefac9131145463484bbb12c9c1d358e/control.npz) | L4 | F | L | 11.9 | 362.3 | 0.70 | 21.8 | 24.4 | 1.1 | — | — | 43.6 |
| [004](../../experiments/trials/908421ffc177468eb31a313e0dceb149.json) · [파형](../../experiments/traces/908421ffc177468eb31a313e0dceb149/control.npz) | L4 | F | L | 11.7 | 376.7 | 0.67 | 45.8 | 55.1 | 1.2 | — | — | 70.0† |
| [005](../../experiments/trials/c6d0ad29955b42209801aab493f4fa1b.json) · [파형](../../experiments/traces/c6d0ad29955b42209801aab493f4fa1b/control.npz) | L5 | S | L | 11.1 | 344.2 | 0.73 | 16.3 | 18.1 | 0.6 | 34.6 | — | 42.7 |
| [006](../../experiments/trials/50ae3bcb7a594996b0080d25f28f012c.json) · [파형](../../experiments/traces/50ae3bcb7a594996b0080d25f28f012c/control.npz) | L5 | S | L | 11.8 | 346.1 | 0.77 | 14.3 | 15.6 | 0.6 | 35.1 | — | 43.8 |
| [007](../../experiments/trials/adf2082d2381429e93a7fb0accf1579e.json) · [파형](../../experiments/traces/adf2082d2381429e93a7fb0accf1579e/control.npz) | L6 | F | L | — | — | — | — | — | — | — | — | 28.4 |
| [008](../../experiments/trials/1a1d4f6c9fb74cc4a1165883d5986cb0.json) · [파형](../../experiments/traces/1a1d4f6c9fb74cc4a1165883d5986cb0/control.npz) | L6 | F | L | — | — | — | — | — | — | — | — | 18.8 |
| [009](../../experiments/trials/61e15912c08d4ca8bb8170c1bc29f9d7.json) · [파형](../../experiments/traces/61e15912c08d4ca8bb8170c1bc29f9d7/control.npz) | C4 | F | L | — | — | — | — | — | — | — | — | 18.4 |
| [010](../../experiments/trials/5d32e55483c9443d943683daaa96266c.json) · [파형](../../experiments/traces/5d32e55483c9443d943683daaa96266c/control.npz) | C4 | F | L | — | — | — | — | — | — | — | — | 17.2 |
| [011](../../experiments/trials/153fc0f87a2f41f9b24e5594de509835.json) · [파형](../../experiments/traces/153fc0f87a2f41f9b24e5594de509835/control.npz) | C5 | F | — | — | — | — | — | — | — | — | — | 7.9 |
| [012](../../experiments/trials/0d88a369c4304022a3c83495f234e7af.json) · [파형](../../experiments/traces/0d88a369c4304022a3c83495f234e7af/control.npz) | C6 | F | L | — | — | — | — | — | — | — | — | 14.7 |

## il-150datasets-v2

| 번호 | 배치 | 판정 | 진입 | 닫기 s | 닫기 Y | 10 mm 이탈 s | 1초 실측 | 1초 목표 | 책상 거리 | 열기 s | 재닫기 s | 종료 s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| [001](../../experiments/trials/0317f4ac462e40da800544060541d49d.json) · [파형](../../experiments/traces/0317f4ac462e40da800544060541d49d/control.npz) | L4 | F | L | 10.8 | 384.0 | 0.67 | 37.2 | 44.9 | 0.4 | 35.9 | — | 50.4 |
| [002](../../experiments/trials/104e60f082824145bcbd3e4a60c2ce47.json) · [파형](../../experiments/traces/104e60f082824145bcbd3e4a60c2ce47/control.npz) | L4 | F | L | 10.7 | 383.9 | 0.67 | 32.9 | 40.1 | 1.0 | 36.3 | — | 46.1 |
| [003](../../experiments/trials/d0c9c30723c548e5bc83927d93920b8a.json) · [파형](../../experiments/traces/d0c9c30723c548e5bc83927d93920b8a/control.npz) | L5 | F | L | 11.0 | 374.6 | 0.60 | 47.8 | 55.5 | 435.9 | — | — | 12.5 |
| [004](../../experiments/trials/bbade5e6c444460aaf38dd65983dd66e.json) · [파형](../../experiments/traces/bbade5e6c444460aaf38dd65983dd66e/control.npz) | L6 | F | L | 11.1 | 374.2 | 0.50 | 73.4 | 85.2 | 439.7 | — | — | 12.2 |
| [005](../../experiments/trials/e113416bc4104e9aaafc930f0b564bbd.json) · [파형](../../experiments/traces/e113416bc4104e9aaafc930f0b564bbd/control.npz) | C4 | F | L | 13.4 | 354.8 | 0.63 | 22.2 | 24.6 | 464.6 | — | — | 17.2 |
| [006](../../experiments/trials/ebe68d7d903240b8a5e6009d29fc1561.json) · [파형](../../experiments/traces/ebe68d7d903240b8a5e6009d29fc1561/control.npz) | C5 | F | L | — | — | — | — | — | — | — | — | 11.5 |
| [007](../../experiments/trials/592a4fe2652a454bade9d2bdf4047134.json) · [파형](../../experiments/traces/592a4fe2652a454bade9d2bdf4047134/control.npz) | C6 | F | L | — | — | — | — | — | — | — | — | 9.8 |
| [008](../../experiments/trials/5850f23362a74dc0bf5c1fbb566e00d0.json) · [파형](../../experiments/traces/5850f23362a74dc0bf5c1fbb566e00d0/control.npz) | R4 | F | L | — | — | — | — | — | — | — | — | 10.3 |
| [009](../../experiments/trials/f4c2bcad37574baf9ba3870d833fac00.json) · [파형](../../experiments/traces/f4c2bcad37574baf9ba3870d833fac00/control.npz) | R6 | F | L | 13.2 | 341.1 | 1.00 | 10.5 | 11.1 | 440.5 | — | — | 21.8 |

## il-150datasets-v3

| 번호 | 배치 | 판정 | 진입 | 닫기 s | 닫기 Y | 10 mm 이탈 s | 1초 실측 | 1초 목표 | 책상 거리 | 열기 s | 재닫기 s | 종료 s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| [001](../../experiments/trials/8c7fc28b30934578a706789c790df1ad.json) · [파형](../../experiments/traces/8c7fc28b30934578a706789c790df1ad/control.npz) | L4 | F | L | 12.5 | 349.5 | 0.80 | 16.2 | 18.5 | 0.2 | 38.7 | — | 48.1 |
| [002](../../experiments/trials/1597d27780244affb58118da1f30f758.json) · [파형](../../experiments/traces/1597d27780244affb58118da1f30f758/control.npz) | L4 | F | L | 12.2 | 333.2 | 1.24 | 7.0 | 8.7 | 0.4 | 37.7 | 57.6 | 70.0† |
| [003](../../experiments/trials/1d84c6eec06e4e3fa1b2b6a87d51c0b9.json) · [파형](../../experiments/traces/1d84c6eec06e4e3fa1b2b6a87d51c0b9/control.npz) | L4 | F | L | 13.1 | 349.5 | 0.97 | 12.3 | 16.6 | 0.8 | 38.4 | — | 50.5 |
| [004](../../experiments/trials/48183a7b37634886876b27b09e26d20a.json) · [파형](../../experiments/traces/48183a7b37634886876b27b09e26d20a/control.npz) | L4 | F | L | 12.2 | 346.7 | 0.80 | 14.6 | 16.1 | 0.8 | 37.3 | — | 43.1 |
| [005](../../experiments/trials/414d8e34d9af46bc9b174466bdf39b62.json) · [파형](../../experiments/traces/414d8e34d9af46bc9b174466bdf39b62/control.npz) | L5 | F | L | 11.9 | 314.1 | 0.97 | 11.3 | 13.1 | 20.3 | — | — | 49.3 |
| [006](../../experiments/trials/30703310f2274d40b51025dea365988a.json) · [파형](../../experiments/traces/30703310f2274d40b51025dea365988a/control.npz) | L5 | F | L | 11.7 | 316.0 | 0.80 | 16.2 | 18.6 | 0.9 | 37.2 | 56.3 | 70.0† |
| [007](../../experiments/trials/ae19826f07204a118951413abede6a67.json) · [파형](../../experiments/traces/ae19826f07204a118951413abede6a67/control.npz) | L6 | S | L | 11.1 | 296.9 | 2.54 | 6.0 | 6.0 | 0.7 | 36.1 | — | 46.9 |
| [008](../../experiments/trials/b738f19e2bf24b2988e52941d6b62054.json) · [파형](../../experiments/traces/b738f19e2bf24b2988e52941d6b62054/control.npz) | L6 | F | L | 11.3 | 288.3 | 1.47 | 5.6 | 7.4 | 0.5 | 37.0 | — | 40.4 |
| [009](../../experiments/trials/5ba081419d374af29ed4da2a59289f0f.json) · [파형](../../experiments/traces/5ba081419d374af29ed4da2a59289f0f/control.npz) | L6 | S | L | 11.2 | 285.7 | 2.57 | 6.2 | 5.3 | 0.6 | 36.6 | — | 45.2 |
| [010](../../experiments/trials/9d10f590f8764e80b207105fd719afcd.json) · [파형](../../experiments/traces/9d10f590f8764e80b207105fd719afcd/control.npz) | C4 | F | C | 9.7 | -8.9 | 0.30 | 37.6 | 38.9 | 373.7 | — | — | 28.7 |
| [011](../../experiments/trials/296cfb24b60648ea9f543712addf88a1.json) · [파형](../../experiments/traces/296cfb24b60648ea9f543712addf88a1/control.npz) | C4 | F | C | 9.4 | -12.2 | 0.33 | 30.4 | 31.8 | 684.2 | — | — | 18.9 |
| [012](../../experiments/trials/21dbe07a50e5465c872bcf8c53b5cc31.json) · [파형](../../experiments/traces/21dbe07a50e5465c872bcf8c53b5cc31/control.npz) | C5 | F | C | 9.5 | -71.5 | 0.43 | 31.4 | 33.8 | 710.3 | — | — | 19.7 |
| [013](../../experiments/trials/79df0cc00e46434b95a1b5754fa187aa.json) · [파형](../../experiments/traces/79df0cc00e46434b95a1b5754fa187aa/control.npz) | C5 | F | C | 9.8 | -10.7 | 0.27 | 27.8 | 28.9 | 343.9 | — | — | 26.1 |
| [014](../../experiments/trials/5e76a4e8768749ff87059edd3aaa4f92.json) · [파형](../../experiments/traces/5e76a4e8768749ff87059edd3aaa4f92/control.npz) | C6 | F | C | 10.1 | -67.5 | 0.43 | 28.3 | 30.8 | 750.1 | — | — | 18.8 |
| [015](../../experiments/trials/206f6c1a9d1847f6b256722905f0d2bf.json) · [파형](../../experiments/traces/206f6c1a9d1847f6b256722905f0d2bf/control.npz) | R4 | F | R | 12.4 | -395.4 | 0.40 | 25.6 | 27.5 | 0.4 | 51.3 | — | 65.3 |
| [016](../../experiments/trials/d163807293fd431292c965e40d93ef86.json) · [파형](../../experiments/traces/d163807293fd431292c965e40d93ef86/control.npz) | R5 | F | LC | — | — | — | — | — | — | — | — | 11.4 |
| [017](../../experiments/trials/fa46c1a3bfd742439d53774398a270ae.json) · [파형](../../experiments/traces/fa46c1a3bfd742439d53774398a270ae/control.npz) | R5 | F | R | 13.7 | -439.6 | 0.33 | 74.2 | 84.2 | 1187.8 | — | — | 17.2 |
| [018](../../experiments/trials/9db1a305fa0945b2b86a6fd1299e9388.json) · [파형](../../experiments/traces/9db1a305fa0945b2b86a6fd1299e9388/control.npz) | R6 | F | R | 14.5 | -445.0 | 0.33 | 71.5 | 82.4 | 0.8 | 52.4 | — | 65.7 |
