#!/usr/bin/env bash
# ============================================================
# AI 平台一鍵部署主控腳本
#
# 用法：
#   ./install.sh              依序跑完所有階段
#   ./install.sh --list       只列出階段，不執行
#   ./install.sh --from 05    從第 05 階段開始跑
#   ./install.sh --only 07    只跑第 07 階段
#   ./install.sh --reset      清掉進度記錄（不會刪除已安裝的東西）
#
# 進度記錄在 .state，裝驅動需要重新開機時，開機後再執行一次就會接續。
# ============================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SCRIPT_DIR/lib/common.sh"

STAGES=(
  "01-host:主機層（套件、NVIDIA 驅動、Docker、Container Toolkit）"
  "02-config:專案資料夾、.env 與各設定檔"
  "03-services:啟動 Ollama／Open WebUI／LiteLLM／PostgreSQL"
  "04-comfyui:安裝 ComfyUI 與 systemd 服務"
  "05-models:下載聊天模型、SDXL 與放大模型"
  "06-grafana-db:建立資料庫唯讀帳號 grafana_ro"
  "07-litellm:LiteLLM 規則、團隊、金鑰，並啟動監控服務"
  "08-openwebui:Open WebUI 管理員帳號與全部設定"
  "09-grafana:匯入三個儀表板"
  "99-verify:驗收檢查"
)

FROM=""; ONLY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --list)
      printf '%-14s %s\n' "階段" "內容"
      for s in "${STAGES[@]}"; do printf '%-14s %s\n' "${s%%:*}" "${s#*:}"; done
      exit 0 ;;
    --from) FROM="${2:-}"; shift 2 ;;
    --only) ONLY="${2:-}"; shift 2 ;;
    --reset) rm -f "$STATE_FILE"; ok "已清除進度記錄 $STATE_FILE"; exit 0 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) die "不認得的參數：$1（用 --help 看用法）" ;;
  esac
done

require_non_root
[ "$ADMIN_EMAIL" != "CHANGE_ME@example.com" ] \
  || die "請先編輯 install.conf，把 ADMIN_EMAIL 改成實際的 email。"
require_sudo

printf '%s\n' "────────────────────────────────────────────────"
printf 'AI 平台部署　開始時間：%s\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')"
printf '安裝目的地：%s\n' "$PLATFORM_DIR"
printf '%s\n' "────────────────────────────────────────────────"

TOTAL_START=$(date +%s)
SUMMARY=()
STARTED=0

for entry in "${STAGES[@]}"; do
  id="${entry%%:*}"; desc="${entry#*:}"

  [ -n "$ONLY" ] && [ "$ONLY" != "$id" ] && continue
  if [ -n "$FROM" ] && [ "$STARTED" -eq 0 ]; then
    [ "$FROM" = "$id" ] || continue
    STARTED=1
  fi

  step "[$id] $desc"
  t0=$(date +%s)
  bash "$STAGES_DIR/$id.sh"
  t1=$(date +%s)
  SUMMARY+=("$(printf '%-14s %4d 秒' "$id" "$((t1 - t0))")")

  # 01-host 裝完驅動需要重開機，會在該腳本裡建立這個旗標
  if [ -f "$INSTALLER_DIR/.reboot-required" ]; then
    rm -f "$INSTALLER_DIR/.reboot-required"
    printf '\n%s請重新開機，開機後再執行一次 ./install.sh，會從這裡接續。%s\n' "$C_YEL" "$C_RST"
    exit 0
  fi
done

TOTAL_END=$(date +%s)
printf '\n%s\n' "────────────────────────────────────────────────"
printf '各階段耗時\n'
for line in "${SUMMARY[@]}"; do printf '  %s\n' "$line"; done
printf '%s\n' "────────────────────────────────────────────────"
printf '總耗時：%d 分 %d 秒\n' "$(((TOTAL_END - TOTAL_START) / 60))" "$(((TOTAL_END - TOTAL_START) % 60))"
printf '\n接著請打開 CHECKLIST.md，完成腳本無法代勞的項目。\n'
