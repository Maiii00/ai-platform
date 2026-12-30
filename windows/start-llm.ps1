<#
.SYNOPSIS
  在 RTX Spark 的 Windows 端啟動 llama-server（推論服務），見 docs/install.md 第 2 步。

.DESCRIPTION
  模型參數在同資料夾的 <Recipe>.ps1（逐字取自 NVIDIA 官方 recipe）。這裡只加上本專案需要的三個參數：
    --alias     固定的模型名稱，要和 .env 的 LLM_SERVED_NAME、config/litellm/litellm-config.yaml 一致
    --metrics   開放 /metrics 給 Prometheus
    --log-file  寫到 logs\llama-server-<日期>.log
  -ListenHost 可以覆蓋 recipe 的 --host（預設 127.0.0.1），只在容器連不到時使用，見 docs/install.md 第 2 步。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File C:\ai-llm\start-llm.ps1 -Recipe qwen3.8-flash-next
#>
param(
    [Parameter(Mandatory = $true)] [string] $Recipe,
    [string] $ServedName = $Recipe,
    [string] $LlamaDir = (Join-Path $PSScriptRoot "llama"),
    [string] $ListenHost = ""
)
$ErrorActionPreference = "Stop"

$exe = Join-Path $LlamaDir "llama-server.exe"
if (-not (Test-Path $exe)) { throw "找不到 $exe，請照 docs/install.md 第 2 步下載 llama.cpp" }

$recipeFile = Join-Path $PSScriptRoot "$Recipe.ps1"
if (-not (Test-Path $recipeFile)) { throw "找不到 recipe：$recipeFile" }
. $recipeFile   # 定義 $RecipeArgs、$RecipeBuild

# 版本和官方驗證的不同時只提醒，不阻止啟動。
# --version 印在 stderr；Windows PowerShell 5.1 在 Stop 模式下會把重新導向的 stderr 當成錯誤中止，這段暫時改成 Continue
$ErrorActionPreference = "Continue"
$versionText = (& $exe --version 2>&1 | Out-String)
$ErrorActionPreference = "Stop"
if ($versionText -match "version:\s*(\d+)" -and [int]$Matches[1] -ne $RecipeBuild) {
    Write-Warning "llama.cpp 是 b$($Matches[1])，官方 recipe 驗證的是 b$RecipeBuild"
}

if ($ListenHost) {
    $i = [Array]::IndexOf($RecipeArgs, "--host")
    if ($i -lt 0) { throw "recipe 裡沒有 --host，無法套用 -ListenHost" }
    $RecipeArgs[$i + 1] = $ListenHost
}

$logDir = Join-Path $PSScriptRoot "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir ("llama-server-{0:yyyyMMdd}.log" -f (Get-Date))

& $exe @RecipeArgs --alias $ServedName --metrics --log-file $logFile
exit $LASTEXITCODE
