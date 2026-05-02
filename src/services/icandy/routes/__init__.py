# routes/__init__.py
"""路由模块初始化"""
from src.services.icandy.routes.image import image_bp
from src.services.icandy.routes.quiz import quiz_bp
from src.services.icandy.routes.distribution import distribution_bp
from src.services.icandy.routes.notify import notify_bp

__all__ = ["image_bp", "quiz_bp", "distribution_bp", "notify_bp"]
