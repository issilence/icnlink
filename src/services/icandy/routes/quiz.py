# routes/quiz.py
"""Quiz 任务相关路由"""
from __future__ import annotations

from hashlib import md5
from flask import Blueprint, request, jsonify
from datetime import datetime, timedelta

from sqlalchemy.orm.exc import StaleDataError
from src.services.icandy.extensions import db, QuizTask, get_redis_client
from src.services.icandy.tasks import (
    async_generate_quiz,
    async_inbound_quiz_task,
)
from src.core.logger import logger

quiz_bp = Blueprint("quiz", __name__, url_prefix="/api/quiz")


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


@quiz_bp.get("/stats")
def get_quiz_stats():
    """获取 Quiz 任务统计信息"""
    try:
        # 1. 待审核 QuizTask 数量
        pending_review_count = QuizTask.query.filter_by(status="pending_review").count()
        # 2. 正在生成中的 QuizTask 数量
        processing_count = QuizTask.query.filter_by(status="pending").count()
        
        # 3. LLM 状态检测 (尝试获取 client 并 ping，若无 ping 则简单尝试)
        is_llm_available = False
        try:
            from src.api.llm_factory import get_llm_client
            llm_client = get_llm_client()
            # 简单的嗅探，这里假设 llm_client 有基础探测能力，或者我们直接默认为 True 如果配置存在
            # 实际上可以调用一个极简的 chat 尝试，但为了性能暂时只检查配置和连通性
            is_llm_available = True if llm_client else False
        except Exception:
            is_llm_available = False

        return jsonify({
            "pending_review_count": pending_review_count,
            "processing_count": processing_count,
            "is_llm_available": is_llm_available
        })
    except Exception as e:
        logger.exception(f"获取统计信息失败: {e}")
        return jsonify(error=str(e)), 500


@quiz_bp.get("/new-tasks")
def get_new_quizzes():
    """获取新增的 Quiz 任务（增量刷新）"""
    since_str = request.args.get("since")
    if not since_str:
        return jsonify([])

    try:
        from datetime import datetime
        since_dt = datetime.fromisoformat(since_str.replace("Z", "+00:00"))
        
        # 获取 since 之后有更新的待审核或失败的任务
        tasks = (
            QuizTask.query
            .filter(QuizTask.updated_at > since_dt)
            .filter(QuizTask.status.in_(["pending_review", "failed"]))
            .order_by(QuizTask.updated_at.desc())
            .all()
        )
        
        # 过滤同一 quiz_no，只保留最新的一条
        unique_tasks = []
        seen_quiz_nos = set()
        for task in tasks:
            if task.quiz_no not in seen_quiz_nos:
                unique_tasks.append(task)
                seen_quiz_nos.add(task.quiz_no)
                
        return jsonify([t.to_dict() for t in unique_tasks])
    except Exception as e:
        logger.error(f"获取新增 Quiz 任务失败: {e}")
        return jsonify(error=str(e)), 500


def _build_quiz_info(task: QuizTask, custom_prompt: str | None = None) -> dict:
    """从 QuizTask 构建 quiz_info 字典（用于重新生成）"""
    info = {"quiz_no": task.quiz_no, "title": task.title, "quiz_type": task.quiz_type}
    if custom_prompt:
        info["custom_prompt"] = custom_prompt
    elif task.prompt:
        info["custom_prompt"] = task.prompt
        
    if task.generated_json:
        info["history_json"] = task.generated_json
    return info


@quiz_bp.get("/quizzes")
def get_quizzes():
    """获取 Quiz 列表"""
    status = request.args.get("status", "pending_review")
    tasks = QuizTask.query.filter_by(status=status).order_by(QuizTask.created_at.desc()).all()
    return jsonify([t.to_dict() for t in tasks])


@quiz_bp.post("/quizzes/<string:task_id>/review")
def review_quiz_task(task_id: str):
    """审核 Quiz 任务"""
    data = request.get_json(force=True) or {}
    action = data.get("action")

    task = QuizTask.query.get(task_id)
    if not task:
        return jsonify(success=False, error="QuizTask not found"), 404

    # 锁校验 (弱校验：仅提示，不硬性拦截，除非版本冲突)
    reviewer_id = data.get("reviewer_id")
    version = data.get("version")

    if version is not None and task.version != version:
        return jsonify(success=False, error="确认失败：数据已被他人修改，请刷新页面后重试 (Version Conflict)"), 409

    try:
        if action == "approve":
            final_json = data.get("final_json")
            if not final_json:
                return jsonify(success=False, error="final_json is required for approve"), 400

            if task.generated_json and not task.history_json:
                task.history_json = []

            task.generated_json = final_json
            task.status = "approved"

            # 更新其他重复任务为 superseded
            QuizTask.query.filter(
                QuizTask.quiz_no == task.quiz_no, QuizTask.id != task.id, QuizTask.status == "pending_review"
            ).update({"status": "superseded"})

            db.session.commit()
            async_inbound_quiz_task.delay(task.id)
            message = "已进入自动入库与级联配图队列"

        elif action == "reject":
            task.status = "rejected"
            QuizTask.query.filter(
                QuizTask.quiz_no == task.quiz_no, QuizTask.id != task.id, QuizTask.status == "pending_review"
            ).update({"status": "superseded"})
            db.session.commit()
            message = "任务已拒绝"

        elif action == "regenerate":
            quiz_info = _build_quiz_info(task, data.get("custom_prompt"))
            task.status = "regenerated"
            QuizTask.query.filter(
                QuizTask.quiz_no == task.quiz_no, QuizTask.id != task.id, QuizTask.status == "pending_review"
            ).update({"status": "superseded"})
            db.session.commit()
            async_generate_quiz.delay([quiz_info])
            message = "重新生成任务已下发"
        else:
            return jsonify(success=False, error="Invalid action"), 400

        # 处理完成后释放锁
        task.locked_by = None
        task.locked_at = None
        db.session.commit()
        return jsonify(success=True, message=message)

    except StaleDataError:
        db.session.rollback()
        return jsonify(success=False, error="确认失败：数据已被他人修改 (Stale Data)"), 409
    except Exception as e:
        db.session.rollback()
        logger.exception(f"审核题目失败: {e}")
        return jsonify(success=False, error=str(e)), 500


@quiz_bp.post("/batch-action")
def batch_quiz_action():
    """批量操作 Quiz 任务"""
    data = request.get_json(force=True) or {}
    tasks_data = data.get("tasks", [])
    if not tasks_data and data.get("task_ids"):
        tasks_data = [{"task_id": tid} for tid in data.get("task_ids")]

    action = data.get("action")

    if not tasks_data or action not in ("reject", "regenerate", "approve"):
        return jsonify(success=False, error="需要 tasks 和有效的 action (approve/reject/regenerate)"), 400

    if anti_shake_check("batch_action_" + action, str(tasks_data), duration=10):
        return jsonify(error="请求过于频繁，请稍后再试"), 429

    success_count = 0
    fail_count = 0
    quiz_infos_to_generate = []

    for item in tasks_data:
        task_id = item.get("task_id")
        task = QuizTask.query.get(task_id)
        if not task:
            fail_count += 1
            continue

        try:
            # 版本校验
            version = item.get("version")
            if version is not None and task.version != version:
                fail_count += 1
                logger.warning(f"Batch action version conflict: task_id={task_id}, client_v={version}, db_v={task.version}")
                continue

            if action == "approve":
                final_json = item.get("final_json")
                if not final_json:
                    fail_count += 1
                    continue
                task.generated_json = final_json
                task.status = "approved"
                async_inbound_quiz_task.delay(task.id)
            elif action == "reject":
                task.status = "rejected"
            elif action == "regenerate":
                task.status = "regenerated"
                custom_prompt = item.get("custom_prompt")
                final_json = item.get("final_json")

                if final_json and isinstance(final_json, dict):
                    task.generated_json = final_json
                if custom_prompt:
                    task.prompt = custom_prompt

                quiz_info = _build_quiz_info(task, custom_prompt)
                quiz_infos_to_generate.append(quiz_info)

            # 更新其他重复任务为 superseded
            QuizTask.query.filter(
                QuizTask.quiz_no == task.quiz_no, QuizTask.id != task.id, QuizTask.status == "pending_review"
            ).update({"status": "superseded"})
            
            # 清除锁
            task.locked_by = None
            task.locked_at = None

            try:
                db.session.commit()
                success_count += 1
            except StaleDataError:
                db.session.rollback()
                fail_count += 1
                logger.warning(f"Batch action stale data error: task_id={task_id}")
        except Exception as e:
            logger.error(f"批量操作失败 task_id={task_id}: {e}")
            db.session.rollback()
            fail_count += 1

    # 集中调用产生1次celery批量任务
    if quiz_infos_to_generate:
        async_generate_quiz.delay(quiz_infos_to_generate)

    return jsonify(
        success=True,
        message=f"操作完成：成功 {success_count}，失败 {fail_count}",
        success_count=success_count,
        fail_count=fail_count,
    )


@quiz_bp.post("/tasks/lock")
def lock_quiz_tasks():
    """锁定题目任务"""
    data = request.get_json(force=True) or {}
    task_ids = data.get("task_ids", [])
    reviewer_id = data.get("reviewer_id")

    if not task_ids or not reviewer_id:
        return jsonify(success=False, error="task_ids and reviewer_id are required"), 400

    try:
        now = datetime.now()
        tasks = QuizTask.query.filter(QuizTask.id.in_(task_ids)).all()
        
        locked_count = 0
        failed_tasks = []

        for task in tasks:
            is_expired = task.locked_at < now - timedelta(minutes=5) if task.locked_at else True
            if not task.locked_by or is_expired or task.locked_by == reviewer_id:
                task.locked_by = reviewer_id
                task.locked_at = now
                locked_count += 1
            else:
                failed_tasks.append({"id": task.id, "locked_by": task.locked_by})

        db.session.commit()
        return jsonify(success=True, locked_count=locked_count, failed_tasks=failed_tasks)
    except Exception as e:
        logger.exception(f"锁定题目任务失败: {e}")
        db.session.rollback()
        return jsonify(success=False, error=str(e)), 500


@quiz_bp.post("/tasks/unlock")
def unlock_quiz_tasks():
    """解锁题目任务"""
    data = request.get_json(force=True) or {}
    task_ids = data.get("task_ids", [])
    reviewer_id = data.get("reviewer_id")

    if not task_ids or not reviewer_id:
        return jsonify(success=False, error="task_ids and reviewer_id are required"), 400

    try:
        tasks = QuizTask.query.filter(
            QuizTask.id.in_(task_ids),
            QuizTask.locked_by == reviewer_id
        ).all()
        
        for task in tasks:
            task.locked_by = None
            task.locked_at = None

        db.session.commit()
        return jsonify(success=True, unlocked_count=len(tasks))
    except Exception as e:
        logger.exception(f"解锁题目任务失败: {e}")
        db.session.rollback()
        return jsonify(success=False, error=str(e)), 500
