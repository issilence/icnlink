from __future__ import annotations

from src.config.config import config as cfg


def get_tts_config() -> dict:
    """返回 TTS 客户端请求配置（API 化后）"""
    return {
        "TTS_API_URL": getattr(cfg, 'TTS_API_URL', 'http://192.168.123.99:8000/v1/audio/speech'),
        "TTS_API_TIMEOUT": int(getattr(cfg, 'TTS_API_TIMEOUT', 300)),
        "QWEN3_TTS_WORK_DIR": getattr(cfg, 'QWEN3_TTS_WORK_DIR', 'data/tts_outputs'),
        "GPU_SERIAL_LOCK_TTL_SECONDS": int(getattr(cfg, 'GPU_SERIAL_LOCK_TTL_SECONDS', 3600)),
        "GPU_SERIAL_LOCK_WAIT_SECONDS": int(getattr(cfg, 'GPU_SERIAL_LOCK_WAIT_SECONDS', 300)),
    }
