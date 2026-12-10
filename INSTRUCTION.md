# Physical AI Ops 새 컴퓨터 배포 및 실행 가이드

이 문서는 아무것도 설치되지 않은 새 컴퓨터에서 프로젝트를 내려받고, ViFailback 실데이터를 준비한 뒤, Docker 빌드와 Terraform 인프라 생성, Key Vault 시크릿 등록, 실제 Azure 30초 배치 스트리밍 검증까지 처음부터 끝까지 따라 할 수 있도록 정리한 실행 매뉴얼입니다.

---

## 0. 사전 준비 (새 컴퓨터 필수 도구 설치)

아래 6개 도구가 설치되어 있어야 합니다.

| 도구 | 최소 버전 | 용도 | 설치 링크 또는 명령어 |
|---|---|---|---|
| Git | 2.40+ | 레포지토리 클론 | https://git-scm.com/downloads |
| Python | 3.11+ (3.12 권장) | 파이프라인 및 테스트 실행 | https://www.python.org/downloads/ |
| Docker Desktop | 최신 | Container Apps용 이미지 빌드 및 푸시 | https://www.docker.com/products/docker-desktop/ |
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

`21 passed`가 출력되면 로컬 코드와 환경이 정상입니다.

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

## 4. 배포 1단계: Docker 이미지 빌드 및 레지스트리 푸시

레포 루트에 포함된 `Dockerfile`로 이미지를 빌드하고 GitHub Container Registry(GHCR)에 푸시합니다.

### 4.1 GHCR 로그인

GitHub Personal Access Token(`write:packages`, `read:packages` 권한)을 발급받은 뒤 로그인합니다.

```bash
echo "<GITHUB_PAT>" | docker login ghcr.io -u <GITHUB_USERNAME> --password-stdin
```

### 4.2 이미지 빌드 및 푸시

```bash
docker build -t ghcr.io/<GITHUB_USERNAME>/physical-ai-ops:latest .
docker push ghcr.io/<GITHUB_USERNAME>/physical-ai-ops:latest
```

> 참고: GHCR 패키지가 Private이면 GitHub Packages 설정에서 Public으로 전환하거나, Azure Container Registry(ACR)를 생성해 푸시하세요.

---

## 5. 배포 2단계: Azure 로그인 및 Terraform 인프라 생성

### 5.1 Azure CLI 로그인 및 구독 선택

```bash
az login
az account list --output table
az account set --subscription "<SUBSCRIPTION_ID>"
```

### 5.2 Terraform 변수 확인 및 초기화

전역 고유 이름 충돌을 피하려면 `name_suffix`를 고유한 숫자나 문자열로 지정합니다.

```bash
cd infra/terraform
terraform init
terraform plan \
  -var="name_suffix=01" \
  -var="container_image=ghcr.io/<GITHUB_USERNAME>/physical-ai-ops:latest"
```

### 5.3 Azure 리소스 생성 (`terraform apply`)

```bash
terraform apply \
  -var="name_suffix=01" \
  -var="container_image=ghcr.io/<GITHUB_USERNAME>/physical-ai-ops:latest"
```

승인 프롬프트에서 `yes`를 입력하면 아래 리소스가 자동 생성됩니다.
- Resource Group (`rg-phyaiops-staging`)
- User-Assigned Managed Identity (`id-phyaiops-staging`) 및 4종 RBAC 권한
- Storage Account + Private Container (`physical-ai-ops`)
- Event Hubs Namespace + Hub (`physical-ai-ingest`)
- Key Vault (RBAC 모드)
- Log Analytics Workspace + Container Apps Environment + Container App (HTTPS 8000 Ingress)

### 5.4 생성된 접속 주소 확인

```bash
terraform output
```

출력된 5개 값(`storage_account_blob_endpoint`, `eventhub_namespace_fqdn`, `key_vault_uri`, `managed_identity_client_id`, `dashboard_url`)을 메모합니다.

---

## 6. 배포 3단계: Azure Key Vault 시크릿 등록

### 6.1 본인 계정에 Key Vault 쓰기 권한 부여 (최초 1회)

RBAC 모드 Key Vault이므로 현재 로그인한 본인 계정에 `Key Vault Secrets Officer` 역할을 부여합니다.

```bash
MY_OID=$(az ad signed-in-user show --query id -o tsv)
KV_ID=$(az keyvault show --name "kv-phyaiops-staging-01" --query id -o tsv)
az role assignment create --assignee "$MY_OID" --role "Key Vault Secrets Officer" --scope "$KV_ID"
```

### 6.2 `anthropic-api-key` 시크릿 저장

```bash
az keyvault secret set \
  --vault-name "kv-phyaiops-staging-01" \
  --name "anthropic-api-key" \
  --value "<YOUR_ANTHROPIC_API_KEY>"
```

Container App이 Managed Identity로 이 시크릿을 읽어 `ANTHROPIC_API_KEY` 환경변수로 자동 주입합니다.

---

## 7. 배포 4단계: 실제 Azure 라이브 30초 배치 스트리밍 검증

### 7.1 본인 계정에 Blob 및 Event Hubs 권한 부여 (로컬에서 Azure로 쏠 때 최초 1회)

```bash
RG="rg-phyaiops-staging"
ST_ID=$(az storage account show -g "$RG" -n "stphyaiopsstaging01" --query id -o tsv)
EH_ID=$(az eventhubs namespace show -g "$RG" -n "evhns-phyaiops-staging-01" --query id -o tsv)

az role assignment create --assignee "$MY_OID" --role "Storage Blob Data Contributor" --scope "$ST_ID"
az role assignment create --assignee "$MY_OID" --role "Azure Event Hubs Data Sender" --scope "$EH_ID"
az role assignment create --assignee "$MY_OID" --role "Azure Event Hubs Data Receiver" --scope "$EH_ID"
```

### 7.2 환경변수 설정 및 라이브 배치 스트리밍 실행

레포 루트로 돌아온 뒤 `terraform output` 값을 환경변수로 넣고 실행합니다.

Windows PowerShell:

```powershell
cd ..\..
$env:AZURE_STORAGE_ACCOUNT_URL = "https://stphyaiopsstaging01.blob.core.windows.net/"
$env:AZURE_STORAGE_CONTAINER = "physical-ai-ops"
$env:AZURE_EVENTHUB_NAMESPACE = "evhns-phyaiops-staging-01.servicebus.windows.net"
$env:AZURE_EVENTHUB_NAME = "physical-ai-ingest"
$env:ANTHROPIC_API_KEY = "sk-ant-..."

python -m physical_ai_ops.edge_replay.local_replay data/vifailback/*/*.hdf5 `
  --profile configs/datasets/vifailback.yaml `
  --storage azure `
  --eventbus azure `
  --diagnostics opus `
  --model-config configs/models/opus_5_5.yaml `
  --prescription-config configs/prescriptions/arm.yaml `
  --batch-sizes 10,10,10,2,10,10 `
  --interval-sec 30
```

macOS / Linux:

```bash
cd ../..
export AZURE_STORAGE_ACCOUNT_URL="https://stphyaiopsstaging01.blob.core.windows.net/"
export AZURE_STORAGE_CONTAINER="physical-ai-ops"
export AZURE_EVENTHUB_NAMESPACE="evhns-phyaiops-staging-01.servicebus.windows.net"
export AZURE_EVENTHUB_NAME="physical-ai-ingest"
export ANTHROPIC_API_KEY="sk-ant-..."

python -m physical_ai_ops.edge_replay.local_replay data/vifailback/*/*.hdf5 \
  --profile configs/datasets/vifailback.yaml \
  --storage azure \
  --eventbus azure \
  --diagnostics opus \
  --model-config configs/models/opus_5_5.yaml \
  --prescription-config configs/prescriptions/arm.yaml \
  --batch-sizes 10,10,10,2,10,10 \
  --interval-sec 30
```

### 7.3 라이브 대시보드 확인

`terraform output dashboard_url`로 출력된 HTTPS 주소에 브라우저로 접속해 에피소드 유입, 판정 분포, 처방전 키, MP4 영상을 확인합니다.

---

## 8. 리소스 정리 (실습 종료 후 과금 방지)

테스트를 마친 뒤 클라우드 리소스를 모두 삭제하려면 아래 명령을 실행합니다.

```bash
cd infra/terraform
terraform destroy -var="name_suffix=01"
```
