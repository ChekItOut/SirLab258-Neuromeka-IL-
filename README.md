# Capstone

[프로젝트 최종 정리](PROJECT_HISTORY.md)에서 초기 ROS 2 개발부터 ACT 모델 계보, 데이터셋, 텔레오프 변경과 실물 검증 결과를 확인할 수 있습니다.

Indy7 ACT 데이터 수집은 프로젝트 루트에서 아래 명령으로 시작합니다. 기본 제어기는 팀 QP native이며, GUI에서 Dataset을 선택한 뒤 Xbox로 텔레오프하고 Home에서 녹화를 시작합니다. [Recorder 조작과 현장 확인](docs/project/act.md)

```bash
./scripts/bin/act record --gui
```

실물 추론은 [기본 실물 추론 명령어](docs/act/experiment-record.md#기본-실물-추론-명령어)로 Temporal Ensembling과 정량 평가 기록을 함께 사용합니다. [모델별 실험 결과](EXPERIMENT_RECORD.md)

## ROS 2 Base

Indy7, Mark7, Xbox QP Teleop, 상태 GUI, D435 두 대를 운용하는 독립 ROS 2 제어 Base입니다. Indy7 드라이버, Mark7, 카메라는 Xbox Teleop과 별도로 사용할 수 있습니다. ACT·VLA 등 상위 실험은 이 Base의 복제본에서 별도로 구성합니다.

지원 환경은 Ubuntu 24.04, ROS 2 Jazzy, Python 3.12입니다. 시스템 전제 조건을 준비한 뒤 새 Bash에서 실행합니다.

```bash
git clone --branch base-v1.0.0 --recurse-submodules /path/to/capstone capstone-base
cd capstone-base
bash scripts/bootstrap.sh
./scripts/bin/indy --help
```

[설치 및 재구축](docs/project/setup.md) · [명령어와 카메라 설정](docs/project/cli.md) · [하드웨어 인터페이스](docs/project/overview.md) · [Xbox 조작](docs/project/teleop.md) · [검증 기록](docs/index.md#검증-기록)

프로젝트 자체 라이선스는 미정입니다. 공개 배포 전에 권리와 라이선스를 확인하세요.
