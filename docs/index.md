# Capstone 문서

- [프로젝트 최종 정리 및 Git 이력](../PROJECT_HISTORY.md)
- [시스템과 독립 하드웨어 인터페이스](project/overview.md)
- [설치, 설정 및 재구축](project/setup.md)
- [명령어, 노드 및 카메라](project/cli.md)
- [Xbox 조작 및 실물 확인](project/teleop.md)
- [공식 Neuromeka ACT 환경과 오프라인 검증](project/act.md)
- [ACT 기능 및 실험 레지스트리](act/experiment_registry.md)

## 검증 기록

사용자가 확인한 **실물 검증 결과**는 [Indy7·Mark7·Xbox](project/teleop.md#실물-검증-결과), [D435 동작과 FPS 측정](project/cli.md#실물-검증-결과), [로컬 환경 명령](project/cli.md#가상환경과-선택-등록)에 기록되어 있습니다.

이전 작업에서 로그와 오프라인 실행으로 확인한 결과입니다.

- 안정화 단계에서 QP, Xbox 입력, Mark7 프로토콜, Camera Launch를 포함한 회귀 테스트 25개가 통과했습니다. 이후 미리보기·노출 인자 변경에서 Camera 회귀 테스트 7개, Home 변경에서 Home·ARM 회귀 테스트 12개가 각각 통과했습니다.
- 명령어 인자 전달과 등록 충돌 처리, SDK 응답과 정지 조건, 카메라 설정 분리를 Mock 또는 Launch 구성 검사로 확인했습니다.
- 같은 PC의 별도 경로에서 새 가상환경으로 Bootstrap 및 일반 colcon 빌드 5개 패키지를 확인했습니다. 이후 카메라와 Home 변경은 각각 `capstone_teleop` 단독 빌드로 확인했습니다. [재구축 범위](project/setup.md#경로-이동-및-빌드-복구)

센서 간 시각 정합성, Alignment의 공간 정확도, 장시간 안정성, 다른 PC에서의 설치, GitHub 원격 Clone은 미검증입니다.
