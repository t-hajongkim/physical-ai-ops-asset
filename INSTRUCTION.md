# Physical AI Ops 새 컴퓨터 배포 및 실행 가이드

이 문서는 아무것도 설치되지 않은 새 컴퓨터에서 프로젝트를 내려받고, ViFailback 실데이터를 준비한 뒤, Docker 빌드와 Terraform 인프라 생성, Key Vault 시크릿 등록, 실제 Azure 30초 배치 스트리밍 검증까지 처음부터 끝까지 따라 할 수 있도록 정리한 실행 매뉴얼입니다.

---

## 0. 사전 준비 (새 컴퓨터 필수 도구 설치)

아래 6개 도구가 설치되어 있어야 합니다.

| 도구 | 최소 버전 | 용도 | 설치 링크 또는 명령어 |
|---|---|---|---|
| Git | 2.40+ | 레포지토리 클론 | https://git-scm.com/downloads |
| Python | 3.11+ (3.12 권장) | 파이프라인 및 테스트 실행 | https://www.python.org/downloads/ |
| Docker Desktop | 최신 (선택) | 로컬 이미지 빌드용 (`az acr build` 사용 시 불필요) | https://www.docker.com/products/docker-desktop/ |
| Azure CLI (`az`) | 2.60+ | Azure 로그인 및 Key Vault 시크릿 등록 | https://learn.microsoft.com/cli/azure/install-azure-cli |
| Terraform | 1.6+ | Azure 인프라 자동 생성 | https://developer.hashicorp.com/terraform/install |
| FFmpeg | 6.0+ | `.hdf5` 카메라 프레임에서 MP4 영상 추출 | Windows: `winget install Gyan.FFmpeg` / macOS: `brew install ffmpeg` |

설치 확인:

```bash
git --version
python --version
docker --version
az --version
terraform --version
ffmpeg -version
```

---

## 1. 프로젝트 다운로드 및 파이썬 환경 구성

### 1.1 레포지토리 클론

```bash
git clone https://github.com/t-hajongkim/physical-ai-ops-asset.git
cd physical-ai-ops-asset
```

### 1.2 가상환경 생성 및 전체 의존성 설치

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -e ".[azure,dashboard,dev]"
```

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[azure,dashboard,dev]"
```

### 1.3 오프라인 테스트 통과 확인

```bash
pytest -v
```

`23 passed`가 출력되면 로컬 코드와 환경이 정상입니다.

---

## 2. ViFailback 실데이터 다운로드 및 MP4 영상 추출

### 2.1 공식 데이터셋 출처
- **원본 HDF5 데이터셋 (필수)**: https://huggingface.co/datasets/sii-rhos-ai/ViFailback-Dataset
- **참고용 LeRobot 변환본**: https://huggingface.co/datasets/sii-rhos-ai/vifailback-dataset-lerobot
- **논문**: https://arxiv.org/html/2512.02787v3

### 2.2 벤치마크 동일 52개 샘플만 다운로드 (약 4.4 GiB)

전체 데이터셋은 478 GiB(5,202개 `.hdf5`)로 매우 크므로, 벤치마크와 동일한 **52개 샘플(약 4.4 GiB)**만 내려받는 전용 스크립트를 실행합니다.

```bash
pip install huggingface_hub
python scripts/download_vifailback_sample.py
```

다운로드가 끝나면 `data/vifailback/<태스크명>/episode_*.hdf5` 형태로 52개 파일이 저장됩니다. 더 적은 개수로 빠르게 테스트하려면 `--limit 5` 옵션을 붙입니다.

```bash
python scripts/download_vifailback_sample.py --limit 5
```

### 2.3 대시보드 재생용 MP4 영상 추출 (선택, 영상 재생 시 필요)

대시보드에서 에피소드별 MP4 영상을 재생하려면 `.hdf5` 안의 `observations/images/cam_high` 이미지를 `output/videos/<task>__<stem>.mp4`로 추출합니다.

```bash
python -c "
import subprocess, tempfile
from pathlib import Path
import h5py

out_dir = Path('output/videos')
out_dir.mkdir(parents=True, exist_ok=True)

for h5_path in sorted(Path('data/vifailback').rglob('*.hdf5')):
    ep_id = f'{h5_path.parent.name}__{h5_path.stem}'
    mp4_path = out_dir / f'{ep_id}.mp4'
    if mp4_path.exists():
        continue
    with h5py.File(h5_path, 'r') as f:
        frames = f['observations/images/cam_high'][:]
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for idx, raw in enumerate(frames):
            (tmp_dir / f'{idx:05d}.jpg').write_bytes(bytes(raw))
        subprocess.run([
            'ffmpeg', '-y', '-loglevel', 'error',
            '-framerate', '30',
            '-i', str(tmp_dir / '%05d.jpg'),
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
            str(mp4_path),
        ], check=True)
    print('created:', mp4_path)
"
```

---

## 3. 로컬 빠른 실행 확인 (Azure 연결 전)

### 3.1 대시보드 서버 실행 (터미널 1)

Windows PowerShell:

```powershell
$env:PHYSICAL_AI_STORE_DIR = "output/local_store"
$env:PHYSICAL_AI_VIDEOS_DIR = "output/videos"
uvicorn physical_ai_ops.dashboard.app:get_default_app --factory --host 127.0.0.1 --port 8000
```

macOS / Linux:

```bash
PHYSICAL_AI_STORE_DIR=output/local_store \
PHYSICAL_AI_VIDEOS_DIR=output/videos \
uvicorn physical_ai_ops.dashboard.app:get_default_app --factory --host 127.0.0.1 --port 8000
```

브라우저에서 `http://127.0.0.1:8000`을 엽니다.

### 3.2 30초 배치 스트리밍 리플레이 실행 (터미널 2)

Mock 진단으로 먼저 흐름을 확인하려면:

```bash
python -m physical_ai_ops.edge_replay.local_replay data/vifailback/*/*.hdf5 \
  --profile configs/datasets/vifailback.yaml \
  --batch-sizes 10,10,10,2,10,10 \
  --interval-sec 30
```

실제 Claude Opus 5.5로 진단하려면 `ANTHROPIC_API_KEY`를 설정한 뒤 `--diagnostics opus`를 추가합니다.

```bash
# Windows PowerShell: $env:ANTHROPIC_API_KEY = "sk-ant-..."
# macOS / Linux:      export ANTHROPIC_API_KEY="sk-ant-..."

python -m physical_ai_ops.edge_replay.local_replay data/vifailback/*/*.hdf5 \
  --profile configs/datasets/vifailback.yaml \
  --diagnostics opus \
  --model-config configs/models/opus_5_5.yaml \
  --prescription-config configs/prescriptions/arm.yaml \
  --batch-sizes 10,10,10,2,10,10 \
  --interval-sec 30
```

브라우저 대시보드에서 에피소드 행을 클릭하면 MP4 영상, 실패 구간 바로가기, 진단 근거(Visual, Sensor, Summary), 원본 JSON 전체 키, `action_proposal.yaml` 전체 키를 실시간으로 확인할 수 있습니다.

---

## 4. 배포 1단계: Azure 로그인, Feature 등록 및 Terraform 인프라 생성

기업 보안 기준(Storage와 Key Vault 공용 접근 차단, 공유키 비활성화, Entra RBAC)을 충족하도록 VNet, Private Endpoint, ACR(`AcrPull`) 조합으로 생성합니다. 모든 리소스 이름, 리전, VNet CIDR, 이미지 태그는 `terraform.tfvars`에서 환경별로 설정합니다.

### 4.1 Azure CLI 로그인 및 필수 기능 등록

```bash
az login
az account set --subscription "<SUBSCRIPTION_ID>"
az feature register --namespace Microsoft.Network --name AllowBringYourOwnPublicIpAddress
```

### 4.2 변수 파일 준비 및 인프라 생성 (`ARM_STORAGE_USE_AZUREAD=true`)

먼저 템플릿을 복사해 본인 환경에 맞게 수정합니다 (`name_suffix`를 비워두면 6자리 고유 접미사가 자동 생성되며, VNet CIDR도 사내망과 겹치지 않게 변경할 수 있습니다).

Windows PowerShell:

```powershell
cd infra\terraform
Copy-Item terraform.tfvars.example terraform.tfvars
$env:ARM_STORAGE_USE_AZUREAD = "true"
terraform init
terraform apply
```

macOS / Linux:

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
export ARM_STORAGE_USE_AZUREAD=true
terraform init
terraform apply
```

생성되는 주요 리소스:
- Resource Group, User-Assigned Managed Identity
- ACR (`var.acr_sku`, `admin_enabled = false`) + `AcrPull` 권한
- VNet (`var.vnet_address_space`), 서브넷 `snet-aca` (`var.aca_subnet_prefix`), `snet-pe` (`var.pe_subnet_prefix`)
- Private Storage Account + Private Key Vault + Private DNS Zone 2개 + Private Endpoint 2개
- Event Hubs Namespace (`local_authentication_enabled = false`) + `var.eventhub_name`
- VNet 통합 Container Apps 환경, 대시보드 앱, Event Hubs 전용 소비 워커 (`var.enable_eventhub_worker = true`)

```bash
terraform output
```

---

## 5. 배포 2단계: ACR 클라우드 빌드 (`az acr build`)

로컬 Docker 로그인이나 외부 PAT 없이 Azure 내부에서 이미지를 빌드해 생성된 ACR에 푸시합니다.

```bash
ACR_NAME=$(terraform -chdir=infra/terraform output -raw acr_name)
az acr build \
  --registry "${ACR_NAME}" \
  --image physical-ai-ops:latest \
  .
```

---

## 6. 배포 3단계: Private Key Vault 시크릿 등록

Key Vault의 데이터 평면(`*.vault.azure.net`)은 공용 접근이 차단되어 있으므로, Azure 관리 평면 API(`management.azure.com`)로 시크릿을 안전하게 등록합니다.

```bash
SUB_ID=$(az account show --query id -o tsv)
RG_NAME=$(terraform -chdir=infra/terraform output -raw resource_group_name)
KV_NAME=$(terraform -chdir=infra/terraform output -raw key_vault_name)
az rest --method PUT \
  --url "https://management.azure.com/subscriptions/${SUB_ID}/resourceGroups/${RG_NAME}/providers/Microsoft.KeyVault/vaults/${KV_NAME}/secrets/anthropic-api-key?api-version=2023-07-01" \
  --body "{\"properties\":{\"value\":\"${ANTHROPIC_API_KEY}\"}}"
```

Container App(대시보드와 Event Hubs 워커)이 Managed Identity로 이 시크릿을 읽어 `ANTHROPIC_API_KEY` 환경변수로 자동 주입합니다.

---

## 7. 배포 4단계: VNet 내부 라이브 30초 배치 스트리밍 검증

Private Endpoint 환경이므로 Container App 내부(`az containerapp exec`)에서 ViFailback 스트리밍을 실행합니다.

### 7.1 분리된 Event Hubs 워커로 비동기 처리 (권장, P2 구조)

전용 Event Hubs 워커가 상시 구독하고 있으므로, 송신 스크립트는 `--publish-only`로 업로드와 이벤트 발행만 수행하고 즉시 종료합니다.

```bash
RG_NAME=$(terraform -chdir=infra/terraform output -raw resource_group_name)
APP_NAME=$(terraform -chdir=infra/terraform output -raw dashboard_app_name)
az containerapp exec -g "${RG_NAME}" -n "${APP_NAME}" --command \
  "python scripts/run_azure_vifailback.py --batch-sizes 10,10,10,2,10,10 --interval-sec 30 --skip-existing --publish-only"
```

### 7.2 단일 프로세스 직접 실행 (워커 미사용 시)

```bash
az containerapp exec -g "${RG_NAME}" -n "${APP_NAME}" --command \
  "python scripts/run_azure_vifailback.py --batch-sizes 10,10,10,2,10,10 --interval-sec 30 --skip-existing --use-eventhub --diagnostics opus"
```

### 7.3 라이브 대시보드 확인

`terraform -chdir=infra/terraform output -raw dashboard_url`로 출력된 HTTPS 주소에 브라우저로 접속해 에피소드 유입, 판정 분포, 처방전 요약 카드 5개, MP4 영상(206 Range 탐색), 키프레임 8장 갤러리, 한국어 진단 근거를 확인합니다.

---

## 8. 리소스 정리 (실습 종료 후 과금 방지)

테스트를 마친 뒤 클라우드 리소스를 모두 삭제하려면 아래 명령을 실행합니다.

```bash
cd infra/terraform
terraform destroy
```
