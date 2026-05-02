#!/bin/bash
# =============================================================================
# TTS Server 启动脚本 - 本地 GPU 机器专用
# 启动独立的 FastAPI TTS 微服务，供 77 等其他服务器拉取/调用
# =============================================================================

cd "$(dirname "$0")" || exit 1

# 自动探测并激活本地虚拟环境
if [ -f ".env/bin/activate" ]; then
    echo "发现本地虚拟环境 .env，正在激活..."
    source .env/bin/activate
elif [ -f ".venv/bin/activate" ]; then
    echo "发现本地虚拟环境 .venv，正在激活..."
    source .venv/bin/activate
fi

# 网络环境配置：使用 Hugging Face 国内镜像源，解决下载超时问题
export HF_ENDPOINT=${HF_ENDPOINT:-"https://hf-mirror.com"}
export HF_HUB_ENABLE_HF_TRANSFER=${HF_HUB_ENABLE_HF_TRANSFER:-0}
export HF_HUB_DOWNLOAD_TIMEOUT=${HF_HUB_DOWNLOAD_TIMEOUT:-300}
export TRANSFORMERS_OFFLINE=${TRANSFORMERS_OFFLINE:-}

# TTS 模型运行环境变量
#export QWEN3_TTS_MODEL_ID=${QWEN3_TTS_MODEL_ID:-Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice}
export QWEN3_TTS_DEVICE=${QWEN3_TTS_DEVICE:-cuda:0}
export QWEN3_TTS_DTYPE=${QWEN3_TTS_DTYPE:-bfloat16}

echo "============================================================================="
echo "启动 TTS 微服务 API - FastAPI Engine"
echo "============================================================================="
echo "TTS Device: $QWEN3_TTS_DEVICE"
echo "TTS Model: $QWEN3_TTS_MODEL_ID"
echo "Service Port: 8000"
echo "============================================================================="

export PYTHONPATH=$(pwd)

exec uvicorn src.services.tts_runner.server:app --host 0.0.0.0 --port 8000
