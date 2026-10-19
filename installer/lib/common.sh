#!/usr/bin/env bash
# ============================================================
# 共用函式庫
# 由 install.sh 與 stages/*.sh 以 source 載入，不要直接執行。
# ============================================================

# ---------- 路徑 ----------
# BASH_SOURCE[0] 是本檔案自己的路徑，取上層目錄當安裝器根目錄
INSTALLER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FILES_DIR="$INSTALLER_DIR/files"
STAGES_DIR="$INSTALLER_DIR/stages"
STATE_FILE="$INSTALLER_DIR/.state"

# ---------- 預設值（會被 install.conf 覆寫） ----------
PLATFORM_DIR="$HOME/ai-platform"
COMFYUI_DIR="$HOME/ComfyUI"
ADMIN_NAME="pc"
ADMIN_EMAIL="CHANGE_ME@example.com"
ADMIN_PASSWORD=""
TEAM_ID="mist"
TEAM_ALIAS="mist"
TEAM_MEMBER_RPM=100
TEAM_MEMBER_TPM=800000
BUDGET_ID="member-default"
BUDGET_MAX=10
BUDGET_DURATION="7d"
BUDGET_RPM=10
BUDGET_TPM=80000
IMAGE_SIZE="1344x768"
IMAGE_STEPS=25

# shellcheck source=/dev/null
[ -f "$INSTALLER_DIR/install.conf" ] && . "$INSTALLER_DIR/install.conf"

SECRETS_DIR="$PLATFORM_DIR/.secrets"

# ---------- 版本與來源（與交接文件一致） ----------
COMFYUI_VERSION="v0.38.0"
TOOLKIT_VERSION="1.20.1"
TOOLKIT_BASE_URL="https://github.com/NVIDIA/nvidia-container-toolkit/releases/download/v${TOOLKIT_VERSION}"

# SDXL 的 sha256 取自 Hugging Face 的 git-lfs 指標檔
# （https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/raw/main/sd_xl_base_1.0_0.9vae.safetensors）
SDXL_URL="https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0_0.9vae.safetensors"
SDXL_SHA256="e6bb9ea85bbf7bf6478a7c6d18b71246f22e95d41bcdd80ed40aa212c33cfeff"
SDXL_SIZE="6938078334"

ESRGAN_URL="https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth"

LITELLM_URL="http://127.0.0.1:4000"
OPENWEBUI_URL="http://127.0.0.1:8080"
GRAFANA_URL="http://127.0.0.1:3000"
COMFYUI_URL="http://172.17.0.1:8188"

# ---------- 訊息輸出 ----------
if [ -t 1 ]; then
  C_RST=$'\033[0m'; C_RED=$'\033[31m'; C_GRN=$'\033[32m'
  C_YEL=$'\033[33m'; C_BLU=$'\033[1;34m'; C_DIM=$'\033[90m'
else
  C_RST=''; C_RED=''; C_GRN=''; C_YEL=''; C_BLU=''; C_DIM=''
fi

log()  { printf '%s │ %s\n' "$(date '+%H:%M:%S')" "$*"; }
step() { printf '\n%s▸ %s%s\n' "$C_BLU" "$*" "$C_RST"; }
ok()   { printf '  %s✓%s %s\n' "$C_GRN" "$C_RST" "$*"; }
skip() { printf '  %s·%s %s%s（已完成，跳過）%s\n' "$C_DIM" "$C_RST" "$C_DIM" "$*" "$C_RST"; }
warn() { printf '  %s!%s %s\n' "$C_YEL" "$C_RST" "$*" >&2; }
die()  { printf '\n%s✗ %s%s\n' "$C_RED" "$*" "$C_RST" >&2; exit 1; }

# ---------- 進度記錄 ----------
# 每完成一小步就把標記寫進 .state，重跑時自動跳過。
# 想重做某一步：把該行從 .state 刪掉，或整個檔案刪掉重來。
state_has() { [ -f "$STATE_FILE" ] && grep -qxF "$1" "$STATE_FILE"; }
state_add() { grep -qxF "$1" "$STATE_FILE" 2>/dev/null || printf '%s\n' "$1" >> "$STATE_FILE"; }
state_del() { [ -f "$STATE_FILE" ] && grep -vxF "$1" "$STATE_FILE" > "$STATE_FILE.tmp" && mv "$STATE_FILE.tmp" "$STATE_FILE"; }

# once <標記> <說明> <指令...>
# 若標記已存在就跳過，否則執行指令、成功後寫入標記。
once() {
  local mark="$1" desc="$2"; shift 2
  if state_has "$mark"; then skip "$desc"; return 0; fi
  log "$desc …"
  "$@"
  state_add "$mark"
  ok "$desc"
}

# ---------- 環境檢查 ----------
require_non_root() {
  [ "$(id -u)" -ne 0 ] || die "請用一般使用者帳號執行（例如 pc），不要用 root 或 sudo 直接跑。腳本會在需要時自行呼叫 sudo。"
}

# 先取得 sudo 授權，並在背景續約，避免長時間下載後票證過期又跳出密碼提示
require_sudo() {
  sudo -v || die "需要 sudo 權限才能安裝套件與操作 Docker。"
  ( while true; do sleep 50; sudo -n true 2>/dev/null || exit; kill -0 "$$" 2>/dev/null || exit; done ) &
}

need_cmd() { command -v "$1" >/dev/null 2>&1 || die "找不到指令 $1，請先執行 01-host.sh。"; }

# ---------- Docker Compose 包裝 ----------
# -f 指定設定檔、--project-directory 讓 ./ 開頭的相對路徑指向 ai-platform
dc() {
  sudo docker compose \
    -f "$PLATFORM_DIR/docker-compose.yml" \
    --project-directory "$PLATFORM_DIR" "$@"
}

# ---------- .env 讀取 ----------
env_get() {
  [ -f "$PLATFORM_DIR/.env" ] || die "找不到 $PLATFORM_DIR/.env，請先執行 02-config.sh。"
  sed -n "s/^$1=//p" "$PLATFORM_DIR/.env" | head -n1
}

# ---------- 等待服務 ----------
# wait_http <網址> <名稱> [秒數]
wait_http() {
  local url="$1" label="$2" timeout="${3:-180}" waited=0
  log "等待 $label 就緒（最多 ${timeout} 秒）…"
  while [ "$waited" -lt "$timeout" ]; do
    if curl -fsS -o /dev/null --max-time 5 "$url"; then
      ok "$label 已就緒"
      return 0
    fi
    sleep 3; waited=$((waited + 3))
  done
  die "$label 在 ${timeout} 秒內沒有回應：$url"
}

# ---------- 下載並驗證 ----------
# download <網址> <目的檔> [sha256] [預期位元組數]
# -C - 表示中斷後可續傳；--retry 3 在網路不穩時自動重試
download() {
  local url="$1" dest="$2" want_sha="${3:-}" want_size="${4:-}"

  if [ -f "$dest" ] && [ -n "$want_sha" ]; then
    if printf '%s  %s\n' "$want_sha" "$dest" | sha256sum -c --status 2>/dev/null; then
      skip "$(basename "$dest")（已存在且雜湊相符）"
      return 0
    fi
    warn "$(basename "$dest") 已存在但雜湊不符，重新下載"
    rm -f "$dest"
  fi

  mkdir -p "$(dirname "$dest")"
  log "下載 $(basename "$dest") …"
  curl -fL --retry 3 --retry-delay 5 -C - --progress-bar -o "$dest" "$url" \
    || die "下載失敗：$url"

  if [ -n "$want_size" ]; then
    local got_size; got_size="$(stat -c %s "$dest")"
    [ "$got_size" = "$want_size" ] \
      || die "$(basename "$dest") 大小不符：預期 $want_size、實際 $got_size"
  fi
  if [ -n "$want_sha" ]; then
    printf '%s  %s\n' "$want_sha" "$dest" | sha256sum -c --status \
      || die "$(basename "$dest") sha256 驗證失敗，檔案可能損毀或來源已更動"
    ok "$(basename "$dest") sha256 驗證通過"
  fi
}

# ---------- API 呼叫 ----------
# 金鑰與請求內容都寫進暫存設定檔交給 curl --config，
# 不放在命令列參數上，避免同一台機器的其他帳號用 ps 看到。
#
# api_call <網址前綴> <授權標頭值> <方法> <路徑> [JSON內容]
api_call() {
  local base="$1" auth="$2" method="$3" path="$4" body="${5:-}"
  local tmp cfg rc
  tmp="$(mktemp -d)"; chmod 700 "$tmp"
  cfg="$tmp/curlrc"
  {
    echo 'silent'
    echo 'show-error'
    echo 'fail-with-body'
    printf 'request = "%s"\n' "$method"
    printf 'url = "%s%s"\n' "$base" "$path"
    printf 'header = "Authorization: %s"\n' "$auth"
    if [ -n "$body" ]; then
      printf '%s' "$body" > "$tmp/body.json"
      echo 'header = "Content-Type: application/json"'
      printf 'data = "@%s"\n' "$tmp/body.json"
    fi
  } > "$cfg"
  curl --config "$cfg"; rc=$?
  rm -rf "$tmp"
  return $rc
}

# LiteLLM 管理 API（用主金鑰）
llm() { api_call "$LITELLM_URL" "Bearer $(env_get LITELLM_MASTER_KEY)" "$@"; }

# Open WebUI 管理 API（用登入取得的 JWT，存在 OW_TOKEN）
ow() { api_call "$OPENWEBUI_URL" "Bearer $OW_TOKEN" "$@"; }

# ---------- 產生密碼 ----------
# 32 字元的十六進位值，用於服務之間的金鑰
gen_hex() { openssl rand -hex 32; }
# 給人輸入的密碼：含大小寫、數字與符號，避開容易混淆的字元
gen_password() { printf 'Ap%s!7' "$(openssl rand -base64 18 | tr -dc 'A-Za-z0-9')"; }
