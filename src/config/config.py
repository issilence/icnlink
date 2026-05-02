import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# 为配置加载定义项目根目录
_CURRENT_FILE = Path(__file__).resolve()
PROJECT_ROOT = _CURRENT_FILE.parents[2]
PROJECT_ENV_PATH = PROJECT_ROOT / "src" / "config" / ".env"


class Config:
    """应用配置管理类

    从环境变量和.env文件加载配置
    """

    def __init__(self):
        """初始化配置实例"""
        self._load_env()
        self._load_from_env_vars()
        self._validate_and_convert()

    def _load_env(self) -> None:
        """从.env文件加载环境变量"""
        env_override = os.getenv("ENV_PATH")
        env_path = Path(env_override).expanduser() if env_override else PROJECT_ENV_PATH

        self._env_path = env_path
        if env_path.exists():
            load_dotenv(env_path)

    def _load_from_env_vars(self) -> None:
        """从环境变量加载配置到Config实例"""
        # 1. 加载默认值
        self._set_defaults()

        # 2. 显式环境变量覆盖
        for key, value in os.environ.items():
            # 通常只关心大写的键,或特定的键
            if key.isupper():
                setattr(self, key, value)

    def _set_defaults(self) -> None:
        """设置默认值"""
        defaults = {
            'GITLAB_BRANCH': 'main',
            'CONFIG_FILE_PATH': 'icnlink-deploy.yaml',
            'REDIS_HOST': 'localhost',
            'REDIS_PORT': 6379,
            'REDIS_DB': 0,
            'REDIS_PASSWORD': '',
            'WEBHOOK_HOST': '0.0.0.0',
            'WEBHOOK_PORT': 2000,
            'WEBHOOK_DEBUG': False,
            'SD_TASK_COUNT': 1,
            'SD_MODEL_NAME': 'v1-5-pruned-emaonly.ckpt',
            'SD_API_URL': 'http://127.0.0.1:7860/sdapi/v1/txt2img',
            # ComfyUI 默认值
            'COMFYUI_API_URL': 'http://127.0.0.1:8188',
            'COMFYUI_MODEL_NAME': 'v1-5-pruned-emaonly.ckpt',
            'COMFYUI_TASK_COUNT': 1,
            'COMFYUI_REQUEST_TIMEOUT': 120,
            'COMFYUI_POLL_INTERVAL': 2,
            'COMFYUI_MAX_WAIT_SECONDS': 300,
            'COMFYUI_MIMOSA_MODEL': '含羞草hans_v12------正式版2-half.safetensors',
            'DOWNLOAD_FOLDER': 'outputs',
            'DOWNLOAD_DIR': 'data/download_images',
            'OUTPUT_DIR': 'data/output_images',
            # WebDAV 默认值
            'WEBDAV_URL': '',
            'WEBDAV_USER': '',
            'WEBDAV_PASSWORD': '',
            'WEBDAV_BASE_FOLDER': '/dav',
            # OSS 默认值
            'OSS_ENDPOINT': '',
            'OSS_BUCKET_NAME': '',
            'OSS_ACCESS_KEY_ID': '',
            'OSS_ACCESS_KEY_SECRET': '',
            'OSS_AK_ID': '',
            'OSS_AK_SECRET': '',
            'OSS_BASE_URL': '',
            # Lsky Pro 图床默认值
            'LSKY_BASE_URL': '',
            'LSKY_EMAIL': '',
            'LSKY_PASSWORD': '',
            'LSKY_STRATEGY_ID': '',
            # Slack 默认值
            'SLACK_POST_URL': '',
            'SLACK_APP_TOKEN': '',
            'SLACK_BOT_TOKEN': '',
            'SLACK_BOT_ID': '',
            'SLACK_CHANNEL_ID': '',
            'SLACK_ALLOWED_CHANNELS': '',
            # Donkey Slack 默认值
            'DONKEY_SLACK_BOT_TOKEN': '',
            'DONKEY_SLACK_APP_TOKEN': '',
            'DONKEY_BOT_ID': '',
            'DONKEY_POST_URL': 'https://slack.com/api/chat.postMessage',
            'DONKEY_CHANNEL_ID': '',
            'DONKEY_SLACK_ALLOWED_CHANNELS': '',
            # 其他默认值
            'LARK_APP_ID': '',
            'LARK_APP_SECRET': '',
            'LARK_DEFAULT_CHAT_ID': 'oc_8b224f5b77cac094f826707e7e3aae56',
            'LOCAL_MYSQL_USER': 'root',
            'LOCAL_MYSQL_PASSWORD': '',
            'LOCAL_MYSQL_HOST': 'localhost',
            'LOCAL_MYSQL_PORT': 3306,
            'LOCAL_MYSQL_DB': 'icandy',
            # 兼容旧配置，保持与LOCAL_MYSQL_配置一致
            'MYSQL_USER': 'root',
            'MYSQL_PASSWORD': '',
            'MYSQL_HOST': 'localhost',
            'MYSQL_PORT': 3306,
            'MYSQL_DB': 'icandy',
            'MYSQL_CHARSET': 'utf8mb4',
            # OpenAI 
            'OPENAI_API_URL': 'https://api.openai.com/v1',
            'OPENAI_API_KEY': '',
            'OPENAI_CHAT_MODEL': 'gemini-3-flash',
            # LLM Provider Configuration
            'LLM_PROVIDER': 'openai',  # Options: 'openai', 'ark'
            # Ark (Volcengine) Configuration
            'ARK_API_URL': 'https://ark.cn-beijing.volces.com/api/v3',
            'ARK_API_KEY': '',
            'ARK_CHAT_MODEL': 'doubao-1-5-pro-256k-250115',
            # Donkey Mysql 配置
            'DONKEY_MYSQL_HOST': 'localhost',
            'DONKEY_MYSQL_USER': 'root',
            'DONKEY_MYSQL_PASSWORD': '',
            'DONKEY_MYSQL_DB': 'donkey',
            'DONKEY_MYSQL_PORT': 3306,
            # ICandy App 配置
            'ICANDY_APP_URL': '',
            'ICANDY_APP_ID': '',
            'ICANDY_APP_KEY': '',
            # 快手 Cookie / Midjourney 配置
            'KUAISHOU_COOKIE': '',
            'DAXIANG_AUTH_TOKEN': '',
            'DAXIANG_URL': 'https://www.daxiangai.top/api/draw',
            # Celery 配置
            'CELERY_WORKER_CONCURRENCY': 4,
            'CELERY_TASK_TIMEOUT': 600,
            'CELERY_TASK_HARD_TIMEOUT': 900,
            # Flask 配置
            'FLASK_PORT': 5001,
            # Qwen3-TTS 配置 (异步队列 API 模式)
            'TTS_API_BASE': 'http://192.168.123.77:15000',
            'TTS_API_URL': 'http://192.168.123.77:15000',  # 兼容旧字段
            'TTS_API_TIMEOUT': 300,
            'TTS_POLL_INTERVAL': 2.0,
            'TTS_MAX_POLL_ATTEMPTS': 150,
            'QWEN3_TTS_WORK_DIR': 'data/tts_outputs',
            'GPU_SERIAL_LOCK_TTL_SECONDS': 3600,
            'GPU_SERIAL_LOCK_WAIT_SECONDS': 300,
            'WEBDAV_TTS_BASE_FOLDER': 'tts',
            'QWEN3_TTS_BASE_MODEL_ID': 'Qwen/Qwen3-TTS-12Hz-1.7B',
        }
        for key, default_value in defaults.items():
            if not hasattr(self, key):
                setattr(self, key, default_value)

    def _validate_and_convert(self) -> None:
        """安全地验证和转换类型"""
        # 整数字段
        int_fields = [
            'REDIS_PORT', 'REDIS_DB', 'WEBHOOK_PORT', 
            'LOCAL_MYSQL_PORT', 'SD_TASK_COUNT',
            'DONKEY_MYSQL_PORT',
            'CELERY_WORKER_CONCURRENCY', 'CELERY_TASK_TIMEOUT',
            'CELERY_TASK_HARD_TIMEOUT', 'FLASK_PORT',
            'COMFYUI_TASK_COUNT', 'COMFYUI_REQUEST_TIMEOUT', 'COMFYUI_MAX_WAIT_SECONDS',
            'TTS_API_TIMEOUT',
        ]
        for field in int_fields:
            val = getattr(self, field, None)
            if val is not None:
                try:
                    setattr(self, field, int(val))
                except (ValueError, TypeError):
                    pass

        # 浮动字段
        float_fields = ['COMFYUI_POLL_INTERVAL']
        for field in float_fields:
            val = getattr(self, field, None)
            if val is not None:
                try:
                    setattr(self, field, float(val))
                except (ValueError, TypeError):
                    pass

        # 布尔字段
        bool_fields = ['WEBHOOK_DEBUG']
        for field in bool_fields:
            val = getattr(self, field, None)
            if val is not None:
                if isinstance(val, str):
                    if val.lower() in ('true', '1', 'yes', 'on'):
                        setattr(self, field, True)
                    elif val.lower() in ('false', '0', 'no', 'off'):
                        setattr(self, field, False)

    def get_project_id(self, project_key: str) -> int:
        """根据项目键获取项目ID

        Args:
            project_key: 项目的键

        Returns:
            项目ID,如果未找到则返回-1
        """
        try:
            val = getattr(self, f"{project_key.upper()}_PROJECT_ID", None)
            return int(val) if val is not None else -1
        except (ValueError, TypeError):
            return -1

    def get(self, key: str, default: Any = None) -> Any:
        """支持类似字典的配置获取方式
        
        Args:
            key: 配置键名
            default: 默认值
            
        Returns:
            配置值或默认值
        """
        return getattr(self, key, default)

    @property
    def project_root(self) -> Path:
        return PROJECT_ROOT


# 全局配置实例
config = Config()
