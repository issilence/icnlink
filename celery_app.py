"""
Celery 引导文件
用于确保 Celery 进程启动时正确加载 Flask 应用配置及 Beat 调度表。

启动命令示例:
worker: celery -A celery_app worker --loglevel=info
beat:   celery -A celery_app beat --loglevel=info
"""

from src.services.icandy.app import create_app
from src.services.icandy.extensions import celery_app

# 初始化 Flask 应用，这会触发 init_celery 并设置 beat_schedule
flask_app = create_app()

# 导出供 Celery 命令行使用的对象
# Celery 会通过 -A celery_app 寻寻找并自动使用名为 'celery_app' 的变量
__all__ = ["celery_app"]
