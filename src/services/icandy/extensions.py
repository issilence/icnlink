from __future__ import annotations

import pytz
import uuid
import os
from celery import Celery
from datetime import datetime
from flask_sqlalchemy import SQLAlchemy

from src.core.redis_store import get_redis_client

# 初始化 Flask 扩展
db = SQLAlchemy()

# Redis 客户端（用于 GPU 锁等）
redis_client = get_redis_client()

# Celery 初始化（broker 和 backend 由 app 工厂设置）
celery_app = Celery(
    "icandy_tasks",
    broker_transport_options={"global_keyprefix": "icandy_tasks:"},
    result_backend_transport_options={"global_keyprefix": "icandy_tasks:"},
)


def get_beijing_time():
    return datetime.now(pytz.timezone('Asia/Shanghai'))


class ImageTask(db.Model):
    __tablename__ = "icandy_image_tasks"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id = db.Column(db.String(8), nullable=False)
    quiz_no = db.Column(db.String(50), nullable=False)
    quiz_name = db.Column(db.String(255), nullable=True)
    image_name = db.Column(db.String(50), nullable=False)
    sd_model_name = db.Column(db.String(255), nullable=False, default="含羞草hans_v12------正式版2-half")
    is_need_compress = db.Column(db.Boolean, nullable=False, default=False)
    image_type = db.Column(db.String(2))
    prompt = db.Column(db.Text, nullable=False)
    negative_prompt = db.Column(db.Text)
    image_width = db.Column(db.Integer, nullable=False)
    image_height = db.Column(db.Integer, nullable=False)
    image_path = db.Column(db.String(255))
    compressed_image_path = db.Column(db.String(255))
    image_size = db.Column(db.Integer)
    compressed_size = db.Column(db.Integer)
    status = db.Column(db.String(20), default="pending")
    retry_count = db.Column(db.Integer, default=0)
    progress_msg = db.Column(db.String(255), nullable=True)  # 生图进度描述
    created_at = db.Column(db.DateTime, default=get_beijing_time)
    updated_at = db.Column(db.DateTime, default=get_beijing_time, onupdate=get_beijing_time)
    locked_by = db.Column(db.String(50), nullable=True)
    locked_at = db.Column(db.DateTime, nullable=True)
    version = db.Column(db.Integer, default=1, nullable=False)

    __mapper_args__ = {"version_id_col": version}

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "group_id": self.group_id,
            "quiz_no": self.quiz_no,
            "quiz_name": self.quiz_name,
            "image_name": self.image_name,
            "sd_model_name": self.sd_model_name,
            "is_need_compress": self.is_need_compress,
            "image_type": self.image_type,
            "prompt": self.prompt,
            "negative_prompt": self.negative_prompt,
            "image_width": self.image_width,
            "image_height": self.image_height,
            "image_path": self.image_path,
            "compressed_image_path": self.compressed_image_path,
            "image_size": self.image_size,
            "compressed_size": self.compressed_size,
            "status": self.status,
            "retry_count": self.retry_count,
            "progress_msg": self.progress_msg,
            "created_at": self.created_at.isoformat() if hasattr(self.created_at, 'isoformat') else str(self.created_at),
            "updated_at": self.updated_at.isoformat() if hasattr(self.updated_at, 'isoformat') else str(self.updated_at),
            "locked_by": self.locked_by,
            "locked_at": self.locked_at.isoformat() if self.locked_at else None,
            "version": self.version,
        }


class QuizTask(db.Model):
    __tablename__ = "icandy_quiz_tasks"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    quiz_no = db.Column(db.String(50), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    quiz_type = db.Column(db.String(10), nullable=False, default="5")
    prompt = db.Column(db.Text, nullable=False)
    generated_json = db.Column(db.JSON, nullable=True)
    history_json = db.Column(db.JSON, nullable=True)
    status = db.Column(db.String(20), default="pending_review")
    progress_msg = db.Column(db.String(255), nullable=True)
    error_msg = db.Column(db.Text, nullable=True)
    retry_count = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=get_beijing_time)
    updated_at = db.Column(db.DateTime, default=get_beijing_time, onupdate=get_beijing_time)
    locked_by = db.Column(db.String(50), nullable=True)
    locked_at = db.Column(db.DateTime, nullable=True)
    version = db.Column(db.Integer, default=1, nullable=False)

    __mapper_args__ = {"version_id_col": version}

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "quiz_no": self.quiz_no,
            "title": self.title,
            "quiz_type": self.quiz_type,
            "prompt": self.prompt,
            "generated_json": self.generated_json,
            "status": self.status,
            "progress_msg": self.progress_msg,
            "error_msg": self.error_msg,
            "retry_count": self.retry_count,
            "created_at": self.created_at.isoformat() if hasattr(self.created_at, 'isoformat') else self.created_at,
            "updated_at": self.updated_at.isoformat() if hasattr(self.updated_at, 'isoformat') else self.updated_at,
            "locked_by": self.locked_by,
            "locked_at": self.locked_at.isoformat() if self.locked_at else None,
            "version": self.version,
        }

class TTSTask(db.Model):
    __tablename__ = "icandy_tts_tasks"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    text = db.Column(db.Text, nullable=False)
    mode = db.Column(db.String(20), default="custom") # custom/clone/design
    instruct = db.Column(db.Text, nullable=True) # 风格描述/情绪指令
    voice = db.Column(db.String(50))
    language = db.Column(db.String(20))
    format = db.Column(db.String(10))
    ref_audio = db.Column(db.Text, nullable=True) # 参考音频 (路径或 Base64)
    ref_text = db.Column(db.Text, nullable=True) # 参考音频文本
    audio_path = db.Column(db.String(255))  # WebDAV 相对路径
    local_path = db.Column(db.String(255))
    model_id = db.Column(db.String(100), nullable=True) # 使用的具体模型变体 ID
    duration_sec = db.Column(db.Float)
    generate_time_sec = db.Column(db.Float)
    status = db.Column(db.String(20), default="pending")
    author = db.Column(db.String(50), default="anonymous")
    error_msg = db.Column(db.Text, nullable=True)
    gender = db.Column(db.String(10), nullable=True) # 冗余字段（可选）
    timestamps = db.Column(db.JSON, nullable=True) # 音频时间戳信息
    speed = db.Column(db.Float, default=1.0) # 播放倍速 (0.5-2.0)
    is_deleted = db.Column(db.Boolean, default=False, nullable=False)
    deleted_at = db.Column(db.DateTime, nullable=True)
    deleted_by = db.Column(db.String(50), nullable=True)
    created_at = db.Column(db.DateTime, default=get_beijing_time)
    updated_at = db.Column(db.DateTime, default=get_beijing_time, onupdate=get_beijing_time)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "text": self.text,
            "mode": self.mode,
            "instruct": self.instruct,
            "voice": self.voice,
            "language": self.language,
            "format": self.format,
            "ref_audio": self.ref_audio,
            "ref_text": self.ref_text,
            "audio_path": self.audio_path,
            "model_id": self.model_id,
            "duration_sec": self.duration_sec,
            "generate_time_sec": self.generate_time_sec,
            "status": self.status,
            "author": self.author,
            "error_msg": self.error_msg,
            "timestamps": self.timestamps,
            "speed": self.speed,
            "created_at": self.created_at.isoformat() if hasattr(self.created_at, 'isoformat') else str(self.created_at),
            "updated_at": self.updated_at.isoformat() if hasattr(self.updated_at, 'isoformat') else str(self.updated_at),
        }

class TTSVoice(db.Model):
    """保存的自定义音色库"""
    __tablename__ = "icandy_tts_voices"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name = db.Column(db.String(100), nullable=False)
    mode = db.Column(db.String(20), default="clone") # clone/design
    ref_audio = db.Column(db.String(255)) # WebDAV 相对路径
    ref_text = db.Column(db.Text, nullable=True)
    instruct = db.Column(db.Text, nullable=True) # 针对该声音的特定控制指令 (对于 design 模式是核心提示词)
    remark = db.Column(db.Text, nullable=True)   # 音色备注/描述 (仅作记录，不参与推理)
    gender = db.Column(db.String(10), nullable=True)
    author = db.Column(db.String(50), default="anonymous")
    is_deleted = db.Column(db.Boolean, default=False, nullable=False)
    deleted_at = db.Column(db.DateTime, nullable=True)
    deleted_by = db.Column(db.String(50), nullable=True)
    created_at = db.Column(db.DateTime, default=get_beijing_time)
    updated_at = db.Column(db.DateTime, default=get_beijing_time, onupdate=get_beijing_time)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "mode": self.mode,
            "ref_audio": self.ref_audio,
            "ref_text": self.ref_text,
            "instruct": self.instruct,
            "remark": self.remark,
            "gender": self.gender,
            "author": self.author,
            "created_at": self.created_at.isoformat() if hasattr(self.created_at, 'isoformat') else str(self.created_at),
        }
