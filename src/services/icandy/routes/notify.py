# routes/notify.py
"""通知相关路由"""
from __future__ import annotations

from flask import Blueprint, request, jsonify

from src.services.icandy.tasks import (
    send_quiz_notice_task,
    send_income_notice_task,
)
from src.services.icandy.icandy_quiz_slack_client import ICandyQuizSlackClient
from src.core.logger import logger

notify_bp = Blueprint("notify", __name__, url_prefix="/api/notify")

slack_client = ICandyQuizSlackClient()


@notify_bp.post("/send_quiz_notice")
def send_quiz_notice():
    """发送 Quiz 通知"""
    data = request.get_json(force=True) or {}
    chat_id = data.get("chat_id")
    if not chat_id:
        return jsonify(error="缺少chat_id参数"), 400
    
    task = send_quiz_notice_task.delay(chat_id)
    return jsonify(status="accepted", task_id=task.id)


@notify_bp.post("/send_income_notice")
def send_income_notice():
    """发送收入通知"""
    data = request.get_json(force=True) or {}
    chat_id = data.get("chat_id")
    if not chat_id:
        return jsonify(error="缺少chat_id参数"), 400
    
    task = send_income_notice_task.delay(chat_id)
    return jsonify(status="accepted", task_id=task.id)


@notify_bp.post("/sent_notice")
def sent_notice():
    """发送实时数据通知"""
    data = request.get_json(force=True) or {}
    channel_id = data.get("channel_id")
    if not channel_id:
        return jsonify(error="缺少channel_id参数"), 400
    
    slack_client.send_notice_by_realtime_data(channel_id)
    return jsonify(status="success", message="实时通知发送完成")
