# routes/distribution.py
"""快手分发相关路由"""
from __future__ import annotations

from hashlib import md5
from flask import Blueprint, request, jsonify

from src.services.icandy.run_fetch import create_distribution_plan
from src.services.icandy.payload_builder import PayloadBuilder, create_resource_infos
from src.services.icandy.lark_notifier import LarkNotifier
from src.services.icandy.extensions import get_redis_client
from src.config.config import config as cfg
from src.core.logger import logger

distribution_bp = Blueprint("distribution", __name__, url_prefix="/api/distribution")


def get_client_ip() -> str:
    """获取客户端真实 IP"""
    if x_forwarded_for := request.headers.get("X-Forwarded-For"):
        return x_forwarded_for.split(",")[0].strip()
    return request.remote_addr


def anti_shake_check(action: str, params: str, duration: int = 10) -> bool:
    """防抖检查"""
    redis_client = get_redis_client()
    param_str = f"{get_client_ip()}-{action}-{params}"
    unique_key = f"icandy_tasks:anti_shake:{md5(param_str.encode()).hexdigest()}"
    if redis_client.exists(unique_key):
        return True
    redis_client.setex(unique_key, duration, "1")
    return False


@distribution_bp.post("/create_ks_distribution_plan")
def create_ks_distribution_plan():
    """创建快手分销计划"""
    data = request.get_json(force=True) or {}

    mini_app_id = data.get("mini_app_id")
    classifications = data.get("classifications")
    title = data.get("distribution_plan_title")
    resource_data = data.get("resource_data")
    cookies = data.get("cookies") or cfg.KUAISHOU_COOKIE

    if anti_shake_check("create_ks_distribution_plan", str(data.get("quiz_infos")) if data.get("quiz_infos") else "", duration=10):
        return jsonify(error="短时间内重复请求，请稍后再试"), 429

    if not all([mini_app_id, classifications, title, resource_data, cookies]):
        return jsonify(error="缺少必需参数: mini_app_id, classifications, distribution_plan_title, resource_data, cookies"), 400

    notifier = LarkNotifier()

    try:
        payload = PayloadBuilder(
            mini_app_id=mini_app_id,
            classifications=classifications,
            distribution_plan_title=title,
            resource_infos=create_resource_infos(resource_data),
        ).build()

        result = create_distribution_plan(payload, cookies)

        if result and (not isinstance(result, dict) or "error" not in result):
            # 获取核心 ID 或摘要，避免发送大对象
            summary = str(result.get("plan_id") or result)[:100] if isinstance(result, dict) else str(result)[:100]
            notifier.notify_task_result(
                task_name=f"创建分销计划: {title}", status="success",
                result=f"结果摘要: {summary}",
            )
            logger.info(f"成功创建分销计划: {result}")
            return jsonify(status="success", result=result)

        error_detail = "分销计划创建失败"
        if isinstance(result, dict) and "error" in result:
            # 仅提取核心错误信息，不发送 raw_result 或 data 详情
            error_detail = f"错误: {result.get('error', '未知错误')}"

        notifier.notify_task_result(task_name=f"创建分销计划: {title}", status="failed", error=error_detail)
        logger.error(f"分销计划创建失败: {error_detail}")
        return jsonify(error=f"分销计划创建失败: {error_detail}"), 500

    except Exception as e:
        logger.exception(f"创建分销计划异常: {e}")
        notifier.notify_task_result(task_name=f"创建分销计划: {title}", status="failed", error=str(e))
        return jsonify(error=str(e)), 500
