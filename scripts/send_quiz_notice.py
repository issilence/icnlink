#!/usr/bin/env python3
import sys
from pathlib import Path


# 获取当前文件的路径
current_file_path = Path(__file__).absolute()
# 获取项目根目录的路径（config/config.py 的父目录的父目录）
project_root = current_file_path.parent.parent
# 添加项目根目录到sys.path（如果还没有添加）
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from src.services.icandy.quiz_notification_service import QuizNotificationService

if __name__ == '__main__':
    service = QuizNotificationService()
    service.send_notice_by_realtime_data()
