# Qwen3.8-Flash-Next（看圖 + MTP）· RTX Spark 128GB · UD-IQ4_XS
#
# 參數逐字取自 NVIDIA Local AI Inference Recipes（2026-12-03 驗證）：
#   models/qwen/qwen3.8-flash-next/rtx-spark/windows/llama-cpp/78gb/iq4-xs/vision-mtp/recipe.yaml
# 驗證環境：llama.cpp b12948、Windows ARM64、驅動 620.91、CUDA 13.5；官方實測輸出 47.25 token/s。
# 本專案另外加的參數（--alias、--metrics、--log-file）在 start-llm.ps1，這份不要改。
#
# 權重：unsloth/Qwen3.8-Flash-Next-GGUF 的 UD-IQ4_XS（四個分檔），官方驗證的版本是 084c631。
# -hf 只會抓 main，第一次下載後就固定在本機快取（%USERPROFILE%\.cache\huggingface\hub）。

$RecipeBuild = 12948

$RecipeArgs = @(
    "-hf", "unsloth/Qwen3.8-Flash-Next-GGUF",
    "-hff", "UD-IQ4_XS/Qwen3.8-Flash-Next-UD-IQ4_XS-00001-of-00004.gguf",
    "--mmproj-url", "https://huggingface.co/unsloth/Qwen3.8-Flash-Next-GGUF/resolve/38bb39ee97821de2c9009abb7e93950eec396e66/mmproj-BF16.gguf",
    "--host", "127.0.0.1",
    "--port", "9931",
    "--batch-size", "2048",
    "--ubatch-size", "512",
    "--ctx-size", "262144",
    "--parallel", "1",
    "-fa", "on",
    "-lzm", "on",
    "--temp", "1.0",
    "--top-p", "0.95",
    "--top-k", "20",
    "--min-p", "0.0",
    "--presence-penalty", "0.0",
    "--repeat-penalty", "1.0",
    "--spec-type", "draft-mtp",
    "--spec-draft-n-max", "3",
    "-hfrd", "ggml-org/Qwen3.8-Flash-Next-GGUF",
    "--spec-draft-model", "mtp-Qwen3.8-Flash-Next-Q8_0.gguf"
)
