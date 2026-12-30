# 0009 RTX Spark：推論在 Windows 原生執行，其他服務放 WSL2 的 Docker

- 狀態：採用（2026-12-26）

**背景**　RTX Spark 是 GB10、128GB 統一記憶體，出廠是 Windows 11 on ARM。主機 A 的做法是所有服務（含推論）都在 Linux 的 Docker 裡；同樣用 GB10 的 DGX Spark（DGX OS）也是以容器跑 vLLM。但 NVIDIA 的 Local AI Inference Recipes 對 RTX Spark 只提供 Windows 原生的 llama.cpp 設定，並註明 Linux 工作要透過 WSL2、目前沒有發布 WSL2 的設定；ComfyUI、微調、NVFP4 量化的 playbook 也都沒有列 RTX Spark。考慮過在 WSL2 的容器裡跑 vLLM，但沒有官方驗證，GPU 能不能在 WSL2 使用也未確認。

**決定**
- 推論：Windows 原生執行 llama-server（llama.cpp b12948），模型用官方 recipe「Qwen3.8-Flash-Next · RTX Spark · 128GB · IQ4_XS · MTP」，參數逐字照抄在 `config/llama-cpp/`，由 `windows/start-llm.ps1` 啟動、Windows 工作排程器在登入時執行。
- 其他服務：WSL2（Ubuntu）+ Docker Desktop，以 compose 管理；容器經由 `host.docker.internal:9931` 呼叫 llama-server。llama-server 只聽 `127.0.0.1`，區網連不到，所有請求仍經過 LiteLLM。
- 不裝 node-exporter、GPU exporter：容器跑在 WSL2 的虛擬機裡，看不到 Windows 主機與 GPU。推論指標由 llama-server 的 `/metrics` 提供。
- WSL2 以 `.wslconfig` 限制在 24GB，讓 llama-server（約 78GB 以上）和容器加起來不超過 128GB。

選 Flash-Next 而不是同樣有 RTX Spark recipe 的 Qwen3.8-27B：官方模型卡的 GPQA Diamond 91.7 對 89.2、HLE 35.9 對 30.8、SWE-bench Multilingual 81.0 對 73.8；RTX Spark 上官方實測輸出約 47 token/s。

**後果**
- 推論用的是 NVIDIA 驗證過的設定；Windows 端和容器端的版本各自管理。
- llama-server 官方 recipe 是 `--parallel 1`，一次只處理一個請求；多人同時使用或評估進行中時會排隊。
- 「容器連得到只聽 127.0.0.1 的 llama-server」「Docker Desktop 的 docker.sock 能讓 Airflow 啟動評估容器」「WSL2 能不能用 GPU」都要在實機確認（install.md 驗證清單標 ★ 的項目）。
- 訓練與圖片／影片生成依賴 WSL2 能否用 GPU，確認前不實作；訓練的基礎模型暫定 Qwen3.8-27B（Flash-Next 的權重 360GB，單機無法微調）。
- 主機的 CPU、記憶體、GPU 目前不進 Prometheus；需要時在 Windows 裝 windows_exporter。
