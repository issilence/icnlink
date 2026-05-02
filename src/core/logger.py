import sys
from loguru import logger as loguru_logger
from src.config.config import config

# 配置日志路径
# 使用配置中的集中式项目根目录
_project_root = config.project_root
_log_dir = _project_root / "logs"
_log_dir.mkdir(parents=True, exist_ok=True)

# 移除默认处理器
loguru_logger.remove()

# 添加文件处理器,支持日志轮转和保留
loguru_logger.add(
    _log_dir / "app_{time:YYYY-MM-DD}.log",
    rotation="00:00",
    retention="30 days",
    compression="zip",
    encoding="utf-8",
    format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level.icon} | {module}:{line} | {message}",
    backtrace=True,
    diagnose=True,
    catch=True,
    enqueue=True,
    level="INFO"
)

# 添加标准输出处理器
loguru_logger.add(
    sys.stdout,
    format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level.icon} | {module}:{line} | {message}",
    level="INFO"
)

# 导出日志实例
logger = loguru_logger