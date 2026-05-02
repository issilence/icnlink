#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys
import os
import subprocess
import atexit
import signal
from pathlib import Path


# 获取当前文件的路径
current_file_path = Path(__file__).absolute()
# 获取项目根目录的路径（config/config.py 的父目录的父目录）
project_root = current_file_path.parent.parent
# 添加项目根目录到sys.path（如果还没有添加）
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))


from src.config.config import config
from src.core.logger import logger
from src.services.icandy.app import db, create_app, celery_app


# 全局变量保存 worker 进程
worker_process = None


def stop_celery_worker():
    """停止后台运行的 Celery worker"""
    global worker_process
    if worker_process:
        logger.info("正在停止 Celery worker 进程...")
        worker_process.terminate()
        try:
            worker_process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            worker_process.kill()
        worker_process = None


def start_celery_worker():
    """在后台启动 Celery worker"""
    global worker_process
    
    # 在 Flask 的 Debug 模式下，主进程会启动一个子进程运行应用。
    # 我们只在子进程(WERKZEUG_RUN_MAIN 为 true)中启动 worker，或者在非 Debug 模式下启动。
    if config.WEBHOOK_DEBUG and os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
        return

    logs_dir = project_root / "logs"
    logs_dir.mkdir(exist_ok=True)
    log_file = logs_dir / "celery_worker.log"

    # 使用 sys.executable 确保使用相同的 Python 环境
    # 命令: celery -A src.main.celery_app worker --loglevel=info
    cmd = [
        sys.executable, "-m", "celery",
        "-A", "src.main.celery_app",
        "worker",
        "--loglevel=info"
    ]

    logger.info(f"正在后台启动 Celery worker (日志输出至: {log_file})...")
    
    try:
        # 以追加模式打开日志文件
        log_f = open(log_file, "a")
        worker_process = subprocess.Popen(
            cmd,
            stdout=log_f,
            stderr=log_f,
            cwd=str(project_root)
        )
        # 注册退出钩子
        atexit.register(stop_celery_worker)
    except Exception as e:
        logger.error(f"启动 Celery worker 失败: {e}")


# 初始化应用，确保celery_app被正确配置
app = create_app()


def main():
    """服务器启动的主入口点"""
    logger.info("正在启动 icandy-auto-tools 统一服务 (Flask)...")

    # 启动 Celery worker
    start_celery_worker()

    # 确保数据库表已创建
    with app.app_context():
        db.create_all()

    # 使用 Flask 自带的 run 方法 (开发环境)
    # 生产环境建议使用 gunicorn: gunicorn -w 4 -b 0.0.0.0:5001 scripts.start_service:app
    app.run(
        host=config.WEBHOOK_HOST,
        port=5001, # 统一使用 5001 端口，或者根据配置调整
        debug=config.WEBHOOK_DEBUG
    )


if __name__ == "__main__":
    main()