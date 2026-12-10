# Physical AI Ops 코드 구조 및 데이터 플로우 가이드

이 문서는 로봇 에피소드 파일이 들어와서 진단 리포트와 개선 처방서, 대시보드까지 흘러가는 전체 코드 구조를 자연스러운 실행 순서대로 정리합니다.

---

## 1. 전체 계층 구조 (누가 위고 누가 아래인가)

```text
[진입점: 부품 조립 및 실행]
  edge_replay/local_replay.py        (로컬 파일 또는 30초 배치 스트리밍 실행)
  edge_replay/mock_replay.py         (JSON 샘플 리플레이)
       │
       ▼ (6개 부품을 조립해 주입)
[지휘자: 전체 흐름 제어]
  pipeline/runner.py                 (PipelineService: 1회 실행 흐름 고정)
       │
       ▼ (표준 소켓과 표준 데이터 박스만 바라봄)
[표준 계약: 코어 규칙]
  core/ports.py                      (6개 부품의 인터페이스 규격)
  schemas/models.py                  (부품 사이를 오가는 5개 Pydantic 데이터 모델)
       ▲
       │ (규격에 맞춰 끼워 넣는 교체 가능 부품들)
[실제 구현 부품들]
  adapters/storage_local.py          (로컬 디스크 저장소)
  adapters/storage_azure_blob.py     (Azure Blob 저장소)
  adapters/event_azure_hubs.py       (Azure Event Hubs 메시지 큐)
  adapters/parser_hdf5.py            (YAML 기반 HDF5 파서)
  sync_validator/scipy_sync.py       (30Hz 시계열 동기화 및 품질 게이트)
  adapters/diagnostics_anthropic.py  (Claude Opus 5.5 2단계 L1/L2 진단)
  hypothesis/aggregator.py           (YAML 기반 도메인별 처방 생성)
  dashboard/app.py                   (FastAPI 실시간 폴링 대시보드)
       ▲
       │ (파이썬 코드 수정 없이 도메인과 모델 교체)
[외부 설정 파일]
  configs/datasets/*.yaml            (데이터셋 스키마 매핑: vifailback 등)
  configs/models/*.yaml              (AI 모델 및 프롬프트 설정: opus_5_5 등)
  configs/prescriptions/*.yaml       (도메인별 처방 규칙: arm, amr 등)
  infra/terraform/*.tf               (Azure 클라우드 인프라 정의)
```

### 왜 이렇게 나누었나
- 지휘자(`pipeline/runner.py`)는 로컬 디스크인지 Azure Blob인지, Mock인지 Claude인지 전혀 모릅니다.
- 오직 `core/ports.py`에 적힌 6개 함수 이름과 `schemas/models.py`의 5개 데이터 형식만 알고 호출합니다.
- 덕분에 로컬 개발에서 Azure 클라우드로 넘어가거나, 로봇팔에서 배달로봇으로 도메인을 바꿔도 코어 코드는 단 한 줄도 수정하지 않습니다.

---

## 2. 표준 계약 (`core/ports.py`와 `schemas/models.py`)

### 2.1 `core/ports.py`: 6개 표준 소켓 (Protocol)

| 소켓 이름 | 필수 메서드 | 역할 |
|---|---|---|
| `StoragePort` | `upload_raw`, `read_bytes`, `save_json`, `save_yaml` | 원본 파일과 진단 결과 저장 및 조회 |
| `EventBusPort` | `publish`, `consume` | 에피소드 도착 알림 전달 |
| `DataParserPort` | `parse(raw_bytes, event)` | 원본 바이너리를 표준 에피소드로 변환 |
| `SyncValidatorPort` | `validate(episode)` | 카메라와 센서 시간축 정렬 및 품질 판정 |
| `DiagnosticsPort` | `screen_level1`, `diagnose_level2` | 1단계 빠른 선별과 2단계 정밀 원인 진단 |
| `HypothesisPort` | `build_proposal(diagnoses)` | 여러 실패 진단을 묶어 최종 처방서 생성 |

### 2.2 `schemas/models.py`: 5개 표준 데이터 박스 (Pydantic)

| 데이터 모델 | 생성 단계 | 핵심 필드 |
|---|---|---|
| `IngestEvent` | 엣지 리플레이 | `episode_id`, `site_id`, `zone_id`, `robot_type`, `control_mode`, `policy_version`, `blob_uri` |
| `UnifiedEpisode` | 데이터 파서 | `signals`(관절, 토크, 액션 시계열), `keyframes`(0.5초 간격 이미지), `duration_sec` |
| `SyncReport` / `SyncedEpisode` | 동기화 검증기 | `target_hz`(30Hz), `max_skew_ms`, `status`(`OK`, `WARN`, `FAILED`) |
| `Level1Screening` / `DiagnosisResult` | AI 진단기 | `verdict`(`PASS`, `INEFFICIENT_PASS`, `FAIL`), `failure_window_sec`, `root_cause_category`, `evidence` |
| `ActionProposal` | 처방 집계기 | `control_mode`, `target_root_cause`, `sim_augmentation_config`(VLA용) 또는 `rule_tuning_config`(규칙기반용) |

---

## 3. 파이프라인 지휘자 (`pipeline/runner.py`)

### 3.1 핵심 동작
- `PipelineService`는 생성자에서 6개 부품을 주입받습니다.
- `run()`이 호출되면 이벤트 버스에서 대기 중인 이벤트를 모두 꺼내 하나씩 5단계를 통과시킵니다.
- **2개의 차단 게이트**:
  1. 동기화 결과가 `FAILED`이면 오염된 데이터이므로 AI 진단을 부르지 않고 건너뜁니다.
  2. L1 선별 결과가 `PASS`이면 정상 작업이므로 비싼 L2 정밀 진단을 건너뛰어 비용을 절감합니다.

### 3.2 수도코드
```text
PipelineService.run():
  diagnoses = []
  for event in event_bus.consume():
      raw = storage.read_bytes(event.blob_uri)
      episode = parser.parse(raw, event)
      synced = sync.validate(episode)

      if synced.sync_report.status == "FAILED":
          continue

      l1 = diagnoser.screen_level1(synced)
      if l1.verdict == "PASS":
          continue

      diag = diagnoser.diagnose_level2(synced, l1)
      storage.save_json("datasets/reports/{episode_id}_diag.json", diag)
      diagnoses.append(diag)

  if diagnoses 비어 있음:
      return None

  proposal = hypothesis.build_proposal(diagnoses)
  storage.save_yaml("datasets/reports/action_proposal.yaml", proposal)
  return proposal
```

---

## 4. 데이터 흐름별 모듈 상세

### 4.1 엣지 리플레이 (`edge_replay/local_replay.py`)

#### 역할과 존재 이유
- 실제 공장의 로봇 엣지 장비 대신 로컬 `.hdf5` 파일을 저장소에 올리고 이벤트를 발행하는 진입점입니다.
- 파일 52개를 한꺼번에 보낼 수도 있고, 실제 공장처럼 `--batch-sizes 10,10,10,2,10,10 --interval-sec 30` 옵션으로 30초 간격으로 나눠 스트리밍할 수도 있습니다.
- CLI 옵션(`--storage`, `--eventbus`, `--diagnostics`)만으로 로컬과 Azure, Mock과 Claude Opus를 자유롭게 조합해 조립합니다.

#### 섹션별 핵심 동작
1. `chunk_paths_by_sizes`: 파일 목록을 지정한 배치 크기 배열(예: `[10, 10, 10, 2, 10, 10]`)대로 자릅니다. 파일이 더 남으면 마지막 배치 크기를 반복합니다.
2. `replay_local_files`: 각 파일의 바이너리를 `storage.upload_raw()`로 올리고 `IngestEvent`를 만들어 `event_bus.publish()`로 보냅니다.
3. `replay_in_batches`: 자른 배치를 순서대로 보내고, 배치마다 콜백(`service.run()`)을 실행한 뒤 다음 배치까지 `interval_sec`만큼 대기합니다. 테스트에서는 `sleep_fn`을 바꿔 0초 만에 30초 대기를 검증합니다.
4. `main`: CLI 인자를 파싱해 6개 부품을 조립한 뒤 일괄 실행 또는 배치 스트리밍을 시작합니다.

#### 수도코드
```text
replay_in_batches(paths, batch_sizes, interval_sec, on_batch_published):
  batches = chunk_paths_by_sizes(paths, batch_sizes)
  for idx, batch in enumerate(batches):
      replay_local_files(batch)          # 파일 업로드 + IngestEvent 발행
      on_batch_published(idx, batch)     # 파이프라인 실행 (service.run)
      if 마지막 배치 아님 and interval_sec > 0:
          sleep_fn(interval_sec)         # 다음 배치까지 대기
  return 각 배치 전송 건수 리스트
```

#### 입출력 스키마
| 구분 | 항목 | 타입 | 설명 |
|---|---|---|---|
| Input (CLI) | `data_files` | `list[Path]` | 리플레이할 원본 `.hdf5` 파일 경로 목록 |
| Input (CLI) | `--storage` / `--eventbus` | `local\|azure` / `memory\|azure` | 저장소와 큐 어댑터 선택 |
| Input (CLI) | `--diagnostics` | `mock\|opus` | 진단기 선택 |
| Input (CLI) | `--batch-sizes` / `--interval-sec` | `str` / `float` | 예: `"10,10,10,2,10,10"` / `30.0` |
| Output | `ActionProposal \| None` | Pydantic model | 마지막 배치의 최종 처방서 |

---

### 4.2 저장소 어댑터 (`adapters/storage_local.py`, `adapters/storage_azure_blob.py`)

#### 역할과 존재 이유
- 로컬 디스크(`LocalDiskStorage`)와 Azure Blob Storage(`AzureBlobStorage`)를 똑같은 `StoragePort` 규격으로 감쌉니다.
- `prefix` 아래의 상대 경로만 허용하며 `..`가 포함된 경로 탈출 시도(예: `../escape.bin`)를 `ValueError`로 차단합니다.
- `AzureBlobStorage.from_env()`는 비밀번호 없는 Managed Identity(`AZURE_STORAGE_ACCOUNT_URL`)를 우선 사용하고, 없을 때만 연결 문자열로 폴백합니다.

#### 수도코드
```text
_blob_name(path):
  역슬래시 -> 슬래시 변환, 선행 '/' 제거
  비어 있거나 '..' 포함 시 ValueError
  return "{prefix}/{rel}" (prefix 있으면) else rel

upload_raw(path, bytes):  Blob 업로드 (overwrite=True) -> return path
read_bytes(path):         downloader = blob.download_blob() -> return downloader.readall()
save_json(path, dict):    UTF-8 JSON 인코딩 -> upload_raw
save_yaml(path, dict):    UTF-8 YAML 인코딩 -> upload_raw
```

#### 입출력 스키마
| 메서드 | Input | Output |
|---|---|---|
| `upload_raw` | `path: str`, `data: bytes` | `str` (논리 경로) |
| `read_bytes` | `path: str` | `bytes` (원본 바이너리) |
| `save_json` / `save_yaml` | `path: str`, `data: dict` | `str` (논리 경로) |

---

### 4.3 이벤트 버스 어댑터 (`adapters/event_azure_hubs.py`)

#### 역할과 존재 이유
- 엣지가 보낸 `IngestEvent`를 Azure Event Hubs로 전달하고, 워커가 꺼내 처리할 수 있게 합니다.
- Pydantic v2의 `model_dump_json()`으로 객체를 JSON 문자열로 포장해 보내고, 받을 때는 `IngestEvent.model_validate_json()`으로 객체 복원과 스키마 검증을 동시에 끝냅니다.
- 테스트용 Fake 브로커도 실제 Azure SDK와 동일한 `receive_batch(on_event_batch=...)` 인터페이스를 사용하므로 운영 코드와 테스트 코드가 같은 경로를 탑니다.

#### 핵심 동작
1. `publish_batch`: 이벤트를 JSON으로 포장해 배치 상자(`create_batch`)에 담습니다. Azure 배치 1MB 한도를 넘겨 `ValueError`가 나면 현재 상자를 먼저 전송하고 새 상자를 열어 이어 담습니다.
2. `consume`: `receive_batch`에 콜백 함수 `_on_event_batch`를 넘겨 도착한 묶음을 `IngestEvent` 리스트로 복원하고, 마지막 이벤트에 `update_checkpoint()`로 읽음 표시(책갈피)를 남깁니다.

#### 수도코드
```text
publish_batch(events):
  batch = producer.create_batch()
  for ev in events:
      payload = _make_event_data(ev.model_dump_json())
      try:
          batch.add(payload)
      except ValueError:                  # 1MB 배치 한도 초과
          producer.send_batch(batch)
          batch = producer.create_batch()
          batch.add(payload)
  남은 batch 전송 -> return 전송 건수

consume():
  collected = []
  _on_event_batch(ctx, batch):
      for item in batch:
          collected.append(IngestEvent.model_validate_json(_decode(item)))
      ctx.update_checkpoint(batch[-1])
  consumer.receive_batch(_on_event_batch, max_batch_size, max_wait_time)
  return collected
```

#### 입출력 스키마
| 메서드 | Input | Output |
|---|---|---|
| `publish` | `event: IngestEvent` | `None` |
| `publish_batch` | `events: list[IngestEvent]` | `int` (전송 건수) |
| `consume` | 없음 | `list[IngestEvent]` |

---

### 4.4 YAML 기반 데이터 파서 (`adapters/parser_hdf5.py` + `configs/datasets/*.yaml`)

#### 역할과 존재 이유
- 로봇 제조사나 데이터셋마다 HDF5 내부 키 경로(예: `observations/qpos`, `observations/images/cam_high`)가 다릅니다.
- 키 경로와 프레임레이트, 키프레임 추출 간격(0.5초당 1장)을 `configs/datasets/*.yaml`로 빼두어, 새 데이터셋이 와도 파이썬 코드 수정 없이 YAML만 추가해 파싱합니다.

#### 수도코드
```text
GenericHdf5Parser.parse(raw_bytes, event):
  YAML 프로필에 정의된 경로대로 qpos, effort, action 시계열 추출
  카메라 스트림에서 0.5초 간격으로 키프레임(JPEG bytes) 추출
  return UnifiedEpisode(signals, keyframes, duration_sec, ...)
```

#### 입출력 스키마
| 구분 | 타입 | 설명 |
|---|---|---|
| Input | `raw_bytes: bytes`, `event: IngestEvent` | 원본 HDF5 바이너리와 메타 이벤트 |
| Output | `UnifiedEpisode` | 표준화된 시계열 신호와 0.5초 간격 키프레임 |

---

### 4.5 30Hz 시계열 동기화 검증기 (`sync_validator/scipy_sync.py`)

#### 역할과 존재 이유
- 로봇 센서와 카메라는 타임스탬프가 어긋나거나 프레임이 빠질 수 있습니다.
- `scipy` 선형 보간(`interp1d`)으로 모든 시계열을 30Hz 공통 시간축에 정렬하고, 최대 시간 오차(`max_skew_ms`)에 따라 `OK`, `WARN`, `FAILED`를 판정합니다.

#### 수도코드
```text
ScipySyncValidator.validate(episode):
  공통 30Hz 시간축 생성 -> 각 센서 채널 선형 보간
  카메라와 센서 간 최대 시간차(max_skew_ms) 계산
  if max_skew_ms > 실패 임계치 or 데이터 손상:
      status = "FAILED"
  elif max_skew_ms > 경고 임계치:
      status = "WARN"
  else:
      status = "OK"
  return SyncedEpisode(episode, sync_report)
```

---

### 4.6 2단계 멀티모달 AI 진단기 (`adapters/diagnostics_anthropic.py` + `configs/models/*.yaml`)

#### 역할과 존재 이유
- 모든 에피소드에 비싼 정밀 진단을 돌리면 비용과 시간이 급증합니다.
- **L1(1단계 선별)**에서 0.5초 간격 키프레임과 센서 피크 요약만으로 `PASS`, `INEFFICIENT_PASS`, `FAIL`을 빠르게 판별하고, 문제가 있는 건만 **L2(2단계 정밀 진단)**로 넘겨 실패 시간 구간과 근본 원인, 시각 및 센서 근거를 JSON으로 추출합니다.

#### 수도코드
```text
screen_level1(synced):
  0.5초 키프레임 + 센서 피크 요약을 L1 프롬프트로 Claude Opus 5.5에 전송
  JSON 파싱 -> return Level1Screening(verdict, needs_deep_diagnosis)

diagnose_level2(synced, l1):
  전체 키프레임 + 시계열 요약 + L1 결과를 L2 프롬프트로 전송
  JSON 파싱 -> return DiagnosisResult(failure_window_sec, root_cause_category, evidence)
```

---

### 4.7 YAML 기반 처방 집계기 (`hypothesis/aggregator.py` + `configs/prescriptions/*.yaml`)

#### 역할과 존재 이유
- 진단 결과 여러 건에서 가장 많이 발생한 근본 원인을 집계하고, 로봇 제어 방식(`vla` 또는 `rule_based`)에 맞는 개선 처방서(`action_proposal.yaml`)를 만듭니다.
- 원인별 처방 템플릿을 `configs/prescriptions/arm.yaml`, `amr.yaml` 등 도메인 YAML로 분리해 로봇팔, 배달로봇, 휴머노이드, 자율주행으로 확장할 때 파이썬 코드를 건드리지 않습니다.

#### 수도코드
```text
RuleBasedHypothesisAggregator.build_proposal(diagnoses):
  근본 원인 빈도 집계 -> 최다 원인(top_cause) 선택
  도메인 YAML에서 top_cause 처방 조회
  if control_mode == "vla":
      sim_augmentation_config 채워서 ActionProposal 반환
  else:
      rule_tuning_config 채워서 ActionProposal 반환
```

---

### 4.8 실시간 대시보드와 Azure 인프라 (`dashboard/app.py`, `infra/terraform/*.tf`)

#### FastAPI 대시보드 (`dashboard/app.py`)
- 저장소(`datasets/reports/`)의 진단 JSON과 `action_proposal.yaml`을 3초 주기로 폴링해 실시간 현황을 보여줍니다.
- 제공 엔드포인트:
  - `GET /`: 실시간 폴링 HTML 대시보드
  - `GET /api/summary`: 전체 건수, 판정 분포, 원인 순위, 에피소드 목록
  - `GET /api/episodes/{episode_id}`: 단건 상세 진단 근거
  - `GET /api/proposal`: 최신 `action_proposal.yaml`
  - `GET /api/videos/{episode_id}.mp4`: MP4 영상 스트리밍 (경로 탈출 차단 포함)

#### Terraform IaC (`infra/terraform/main.tf`, `variables.tf`, `outputs.tf`)
- Azure 리소스 5종을 코드로 한 번에 생성합니다: Storage Account(컨테이너 포함), Event Hubs(네임스페이스와 허브), Key Vault, User-Assigned Managed Identity(Blob, Event Hubs, Key Vault 3종 RBAC 권한 포함), Container Apps(대시보드 앱).
