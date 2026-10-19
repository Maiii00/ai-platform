#!/usr/bin/env bash
# ============================================================
# 01 主機層：基本套件、Docker、NVIDIA Container Toolkit、NVIDIA 驅動
#
# 驅動放在最後，因為它是唯一需要重新開機的步驟：
# 其他東西先裝完，重開一次機就能直接接著跑 02。
# ============================================================
set -euo pipefail
# shellcheck source=../lib/common.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lib/common.sh"

require_non_root
require_sudo

# ---------- 1. 基本套件 ----------
install_packages() {
  # update 讓 apt 取得最新的套件清單；-y 自動回答「是」
  sudo apt-get update
  # curl 下載與呼叫 API、git 取得 ComfyUI、python3-venv 建虛擬環境、
  # jq 組裝與解析 JSON、openssl 產生密鑰、ubuntu-drivers-common 提供 ubuntu-drivers 指令
  sudo apt-get install -y \
    curl git python3-venv jq openssl ca-certificates ubuntu-drivers-common
}
once host:packages "安裝基本套件" install_packages

# ---------- 2. Docker ----------
install_docker() {
  # docker.io 是 Docker 引擎、docker-compose-v2 提供 docker compose 子指令
  # 不用 Docker Desktop：Linux 版跑在獨立 VM 裡，容器用不到 GPU
  sudo apt-get install -y docker.io docker-compose-v2
  # enable 設定開機自動啟動，--now 表示現在就啟動
  sudo systemctl enable --now docker
}
if command -v docker >/dev/null 2>&1 && sudo docker version >/dev/null 2>&1; then
  skip "Docker（已安裝且可運作）"; state_add host:docker
else
  once host:docker "安裝 Docker" install_docker
fi

# ---------- 3. NVIDIA Container Toolkit ----------
# 這個工具不會隨 apt 更新，必須從 GitHub 下載指定版本的 .deb 安裝。
# 壓縮檔用官方同時發布的 checksums.txt 驗證，不需要在腳本裡寫死雜湊值。
install_toolkit() {
  local tmp tarball sums want pkgdir
  tmp="$(mktemp -d)"
  tarball="$tmp/nvidia-container-toolkit_${TOOLKIT_VERSION}_deb_amd64.tar.gz"
  sums="$tmp/checksums.txt"

  download "$TOOLKIT_BASE_URL/nvidia-container-toolkit_${TOOLKIT_VERSION}_deb_amd64.tar.gz" "$tarball"
  download "$TOOLKIT_BASE_URL/nvidia-container-toolkit_${TOOLKIT_VERSION}_checksums.txt" "$sums"

  # checksums.txt 每行是「雜湊值 檔名」，取出 tar.gz 那一行的雜湊
  want="$(awk -v f="nvidia-container-toolkit_${TOOLKIT_VERSION}_deb_amd64.tar.gz" \
          'index($2, f) > 0 {print $1; exit}' "$sums")"
  [ -n "$want" ] || die "官方 checksums.txt 裡找不到 tar.gz 的雜湊值，請確認版本 $TOOLKIT_VERSION 是否存在"
  printf '%s  %s\n' "$want" "$tarball" | sha256sum -c --status \
    || die "Container Toolkit 壓縮檔驗證失敗"
  ok "Container Toolkit 壓縮檔驗證通過"

  tar -xzf "$tarball" -C "$tmp"
  pkgdir="$tmp/release-v${TOOLKIT_VERSION}-stable/packages/ubuntu18.04/amd64"
  [ -d "$pkgdir" ] || die "解壓後找不到套件資料夾：$pkgdir"

  # 四個套件一起交給 apt，由 apt 處理安裝順序與相依性
  sudo apt-get install -y \
    "$pkgdir/libnvidia-container1_${TOOLKIT_VERSION}-1_amd64.deb" \
    "$pkgdir/libnvidia-container-tools_${TOOLKIT_VERSION}-1_amd64.deb" \
    "$pkgdir/nvidia-container-toolkit-base_${TOOLKIT_VERSION}-1_amd64.deb" \
    "$pkgdir/nvidia-container-toolkit_${TOOLKIT_VERSION}-1_amd64.deb"

  # 把 NVIDIA 的容器執行環境登記到 /etc/docker/daemon.json，再重啟 Docker 讓設定生效
  sudo nvidia-ctk runtime configure --runtime=docker
  sudo systemctl restart docker

  rm -rf "$tmp"
}
if dpkg-query -W -f='${Version}' nvidia-container-toolkit 2>/dev/null | grep -q "^${TOOLKIT_VERSION}"; then
  skip "NVIDIA Container Toolkit $TOOLKIT_VERSION（已安裝）"; state_add host:toolkit
else
  once host:toolkit "安裝 NVIDIA Container Toolkit $TOOLKIT_VERSION" install_toolkit
fi

# ---------- 4. NVIDIA 驅動（最後做，需要重新開機） ----------
install_driver() {
  # autoinstall 會安裝套件庫判定的推薦版本（相當於「軟體與更新 → 其他驅動程式」裡標示 recommended 的那一項）
  sudo ubuntu-drivers autoinstall
  touch "$INSTALLER_DIR/.reboot-required"
}
if nvidia-smi >/dev/null 2>&1; then
  skip "NVIDIA 驅動（nvidia-smi 已可執行）"
  state_add host:driver
  nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader | sed 's/^/  GPU: /'
else
  once host:driver "安裝 NVIDIA 驅動（套件庫推薦版）" install_driver
  warn "驅動安裝完成，需要重新開機才會生效"
fi
