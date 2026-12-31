<#
.SYNOPSIS
  切換 RTX Spark 的記憶體用途：llm（對話，llama-server）或 media（ComfyUI 生成圖片、影片），見 docs/install.md 第 13 步。

.DESCRIPTION
  Flash-Next 約占 78GB，和 ComfyUI 的影片模型放不進同一個 128GB，所以一次只跑一邊：
    media  停止排程 ai-llm 與 llama-server，釋放記憶體給 ComfyUI
    llm    請 ComfyUI 卸載模型（POST /free），再啟動排程 ai-llm，等 llama-server 的 /health 回 200
  media 模式期間，Open WebUI、LiteLLM 與 Airflow 的排程評估都會失敗。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File C:\ai-llm\switch-mode.ps1 media
  powershell -ExecutionPolicy Bypass -File C:\ai-llm\switch-mode.ps1 llm
#>
param(
    [Parameter(Mandatory = $true, Position = 0)] [ValidateSet("llm", "media")] [string] $Mode,
    [string] $TaskName = "ai-llm",
    [string] $LlmUrl = "http://127.0.0.1:9931",
    [string] $ComfyUrl = "http://127.0.0.1:8188",
    [int] $TimeoutSeconds = 900
)
$ErrorActionPreference = "Stop"

function Get-FreeMemoryGB {
    # FreePhysicalMemory 的單位是 KB
    [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB, 1)
}

if ($Mode -eq "media") {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    $procs = Get-Process -Name llama-server -ErrorAction SilentlyContinue
    if ($procs) {
        $procs | Stop-Process -Force
        $procs | Wait-Process -Timeout 60 -ErrorAction SilentlyContinue
    }
    Write-Host "llama-server 已停止，可用記憶體約 $(Get-FreeMemoryGB) GB。現在可以用 ComfyUI；用完執行 switch-mode.ps1 llm 恢復對話。"
    exit 0
}

try {
    $body = '{"unload_models": true, "free_memory": true}'
    Invoke-RestMethod -Method Post -Uri "$ComfyUrl/free" -ContentType "application/json" -Body $body -TimeoutSec 30 | Out-Null
    Write-Host "已請 ComfyUI 卸載模型"
} catch {
    Write-Host "ComfyUI 沒有回應（可能沒開，或不是 $ComfyUrl），略過卸載"
}

Start-ScheduledTask -TaskName $TaskName
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
while ((Get-Date) -lt $deadline) {
    try {
        $r = Invoke-WebRequest -Uri "$LlmUrl/health" -UseBasicParsing -TimeoutSec 5
        if ($r.StatusCode -eq 200) {
            Write-Host "llama-server 已就緒，可用記憶體約 $(Get-FreeMemoryGB) GB"
            exit 0
        }
    } catch {
        # 503 代表模型還在載入；連不上代表還在啟動
    }
    Start-Sleep -Seconds 5
}
throw "等了 $TimeoutSeconds 秒 llama-server 仍未就緒，請看 C:\ai-llm\logs\ 的 log"
