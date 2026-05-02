# routes/image.py
"""图片任务相关路由"""
from __future__ import annotations

from sqlalchemy.orm.exc import StaleDataError
from hashlib import md5
from flask import Blueprint, request, jsonify
from celery.result import AsyncResult

from src.api import ComfyUIClient
from src.services.icandy.extensions import db, ImageTask, QuizTask, get_redis_client
from src.services.icandy.tasks import (
    generate_image_task,
    upload_to_oss_task,
    async_inbound_quiz_task,
    async_generate_prompt_and_image_task,
)
from src.utils.snow_flake import Snowflake
from src.config.config import config as cfg
from src.core.logger import logger
from datetime import datetime, timedelta

snowflake = Snowflake()
image_bp = Blueprint("image", __name__, url_prefix="/api/image")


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


@image_bp.get("/stats")
def get_image_stats():
    """获取图片任务统计信息"""
    try:
        from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient
        db_client = ICandyQuizDBClient()
        
        # 1. 待配图题目数量 (没有图片且未删除)
        no_image_quizzes = db_client.get_no_image_quiznos()
        no_image_count = len(no_image_quizzes)
        
        # 2. 待审核图片任务数量
        pending_review_count = ImageTask.query.filter_by(status="generated").count()
        
        # 3. 正在生成中的任务数量
        processing_count = ImageTask.query.filter_by(status="pending").count()
        
        # 4. ComfyUI 状态
        comfyui_client = ComfyUIClient()
        is_comfyui_available = comfyui_client.ping()

        return jsonify({
            "no_image_count": no_image_count,
            "pending_review_count": pending_review_count,
            "processing_count": processing_count,
            "is_comfyui_available": is_comfyui_available
        })
    except Exception as e:
        logger.exception(f"获取统计信息失败: {e}")
        return jsonify(error=str(e)), 500


@image_bp.get("/new-tasks")
def get_new_image_tasks():
    """获取新增的图片任务（增量刷新）"""
    since_str = request.args.get("since")
    if not since_str:
        return jsonify([])

    try:
        from datetime import datetime
        since_dt = datetime.fromisoformat(since_str.replace("Z", "+00:00"))
        
        # 获取 since 之后有更新的待审核图片任务
        tasks = (
            ImageTask.query
            .filter(ImageTask.updated_at > since_dt)
            .filter(ImageTask.status == "generated")
            .order_by(ImageTask.updated_at.desc())
            .all()
        )
        
        # 过滤同一 quiz_no，只保留最新的一条展示
        unique_tasks = []
        seen_quiz_nos = set()
        for task in tasks:
            if task.quiz_no not in seen_quiz_nos:
                unique_tasks.append(task)
                seen_quiz_nos.add(task.quiz_no)
                
        return jsonify([t.to_dict() for t in unique_tasks])
    except Exception as e:
        logger.error(f"获取新增图片任务失败: {e}")
        return jsonify(error=str(e)), 500


@image_bp.get("/pending-quizzes")
def get_pending_quizzes():
    """获取待配图探测列表"""
    try:
        from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient
        db_client = ICandyQuizDBClient()
        quizzes = db_client.get_no_image_quiznos()
        
        # 查找已经在处理中或处于待审核状态的 quiz_no
        # 状态包括 "pending" (处理中) 或 "generated" (待审核)
        processing_tasks = ImageTask.query.filter(
            ImageTask.status.in_(["pending", "generated"])
        ).with_entities(ImageTask.quiz_no, ImageTask.status).all()
        
        # 创建一个字典，快速查找正在处理或待审核的 quiz_no 状态
        processing_status_map = {task.quiz_no: task.status for task in processing_tasks}
        
        result = []
        for q in quizzes:
            quiz_no = q[0]
            status = processing_status_map.get(quiz_no, "idle")
            result.append({
                "quiz_no": quiz_no, 
                "quiz_name": q[1],
                "status": status # "idle", "pending", "generated"
            })
            
        return jsonify(result)
    except Exception as e:
        logger.exception(f"获取待配图片列表失败: {e}")
        return jsonify(error=str(e)), 500


@image_bp.get("/quizzes/<string:quiz_no>/prompt")
def get_quiz_prompt(quiz_no: str):
    """获取指定题目的提示词"""
    try:
        from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient
        db_client = ICandyQuizDBClient()
        prompt, negative_prompt = db_client.get_quiz_prompt(quiz_no)
        if not prompt:
            logger.warning(f"题目 {quiz_no} 没有提示词")
        return jsonify({
            "prompt": prompt,
            "negative_prompt": negative_prompt
        })
    except Exception as e:
        logger.exception(f"获取题目提示词失败: {e}")
        return jsonify(error=str(e)), 500


@image_bp.post("/tasks/generate")
def create_tasks():
    """创建图片生成任务"""
    try:
        data = request.get_json(force=True) or {}
        image_prompt = data.get("image_prompt", [])
        if not image_prompt:
            return jsonify(error="prompt is required"), 400

        logger.info(f"接收到图片生成任务请求，任务数量: {len(image_prompt)}")

        image_width = int(data.get("image_width", 512))
        image_height = int(data.get("image_height", 512))
        if not (128 <= image_width <= 4096 and 128 <= image_height <= 4096):
            return jsonify(error="图片尺寸必须在128-4096之间"), 400

        sd_model_name = data.get("sd_model_name", cfg.SD_MODEL_NAME)
        image_type = str(data.get("image_type", "0"))
        is_need_compress = bool(data.get("is_need_compress", True))

        tasks_to_add = []
        for prompt_data in image_prompt:
            prompt = prompt_data.get("prompt", "")
            quiz_no = prompt_data.get("quiz_no") or prompt_data.get("group_name", "")
            quiz_name = prompt_data.get("quiz_name") or prompt_data.get("group_name", "")
            if not prompt and not quiz_no:
                continue

            group_id = snowflake.generate()
            negative_prompt = prompt_data.get("negative_prompt", "")

            for _ in range(cfg.SD_TASK_COUNT):
                tasks_to_add.append(ImageTask(
                    group_id=group_id,
                    quiz_no=quiz_no,
                    quiz_name=quiz_name,
                    image_name=quiz_no,
                    sd_model_name=sd_model_name,
                    image_type=image_type,
                    is_need_compress=is_need_compress,
                    image_width=image_width,
                    image_height=image_height,
                    prompt=prompt or "PENDING_PROMPT",
                    negative_prompt=negative_prompt,
                    status="pending",
                ))

        db.session.add_all(tasks_to_add)
        db.session.commit()

        created_tasks = []
        for task in tasks_to_add:
            if task.prompt and task.prompt != "PENDING_PROMPT":
                generate_image_task.delay(
                    task.id, task.group_id, task.prompt, task.negative_prompt,
                    task.image_width, task.image_height, task.sd_model_name,
                )
            else:
                # 触发异步生成提示词及绘图
                async_generate_prompt_and_image_task.delay(
                    task.id, task.quiz_no, task.image_width, task.image_height, task.sd_model_name
                )
            created_tasks.append(task.to_dict())

        return jsonify(created_tasks), 201

    except Exception as e:
        logger.exception(f"创建图片生成任务失败: {e}")
        db.session.rollback()
        return jsonify(error=str(e)), 500


@image_bp.post("/tasks/<string:task_id>/review")
def review_task(task_id: str):
    """审核图片任务"""
    data = request.get_json(force=True) or {}
    action = data.get("action")

    task = ImageTask.query.get(task_id)
    if not task:
        return jsonify(success=False, error="Task not found"), 404

    # 锁校验 (弱校验：仅提示，不硬性拦截，除非版本冲突)
    reviewer_id = data.get("reviewer_id")
    version = data.get("version")
    
    if version is not None and task.version != version:
        return jsonify(success=False, error="数据已被他人修改，请刷新页面后重试 (Version Conflict)"), 409

    # if task.locked_by and task.locked_by != reviewer_id:
    #     if task.locked_at and task.locked_at > datetime.now() - timedelta(minutes=5):
    #         return jsonify(success=False, error=f"任务已被他人锁定 ({task.locked_by})"), 403

    if action == "approve":
        task.status = "approved"
        if task.image_path:
            img_to_save = task.compressed_image_path if (task.is_need_compress and task.compressed_image_path) else task.image_path
            if img_to_save.startswith(("http://", "https://")):
                notify_url = img_to_save
            else:
                oss_base_url = cfg.OSS_BASE_URL.rstrip("/") + "/" if cfg.OSS_BASE_URL else ""
                notify_url = oss_base_url + img_to_save if oss_base_url else None

            if task.image_path == img_to_save:
                upload_to_oss_task.delay(task.image_path, task.quiz_no, notify_url)
            else:
                upload_to_oss_task.delay(task.image_path)
                
            if task.is_need_compress and task.compressed_image_path:
                if task.compressed_image_path == img_to_save:
                    upload_to_oss_task.delay(task.compressed_image_path, task.quiz_no, notify_url)
                else:
                    upload_to_oss_task.delay(task.compressed_image_path)

    elif action == "reject":
        # 丢弃任务，不重绘
        task.status = "rejected"
        
    elif action in ["regenerate", "regenerate_immediate"]:
        # 重新生成任务
        task.status = "regenerated" # 标记原任务已通过重绘处理
        
        # 检查 SD API 是否可用
        comfyui_client = ComfyUIClient()
        if not comfyui_client.ping():
            return jsonify(success=False, error="ComfyUI 当前不可用，请检查服务状态"), 503

        new_prompt = data.get("prompt") or task.prompt
        new_task = ImageTask(
            group_id=task.group_id,
            quiz_no=task.quiz_no,
            quiz_name=task.quiz_name,
            image_name=task.image_name,
            prompt=new_prompt,
            negative_prompt=data.get("negative_prompt") or task.negative_prompt,
            image_width=data.get("image_width") or task.image_width,
            image_height=data.get("image_height") or task.image_height,
            sd_model_name=data.get("sd_model_name") or task.sd_model_name,
            image_type=task.image_type,
            is_need_compress=task.is_need_compress,
            status="pending",
        )
        db.session.add(new_task)
        db.session.commit()
        generate_image_task.delay(
            new_task.id, new_task.group_id, new_task.prompt,
            new_task.negative_prompt, new_task.image_width,
            new_task.image_height, new_task.sd_model_name,
        )
    else:
        return jsonify(success=False, error="Invalid action"), 400

    # 将同一个 quiz_no 下其他待审核状态（generated）的任务标记为已失效
    ImageTask.query.filter(
        ImageTask.quiz_no == task.quiz_no,
        ImageTask.id != task.id,
        ImageTask.status == "generated"
    ).update({"status": "superseded"})

    db.session.commit()

    # 最后执行一次版本保障提交 (捕获 StaleDataError)
    try:
        db.session.commit()
    except StaleDataError:
        db.session.rollback()
        return jsonify(success=False, error="操作失败：数据已被他人修改"), 409

    return jsonify(success=True)


@image_bp.post("/tasks/batch-review")
def batch_review_tasks():
    """批量审核图片任务"""
    try:
        data = request.get_json(force=True) or {}
        tasks_data = data.get("tasks", [])
        if not tasks_data and data.get("task_ids"):
            # 兼容旧格式，但无法提供版本校验
            tasks_data = [{"task_id": tid} for tid in data.get("task_ids")]
            
        action = data.get("action")
        reviewer_id = data.get("reviewer_id")
        
        if not tasks_data or not action:
            return jsonify(success=False, error="tasks and action are required"), 400

        logger.info(f"批量处理图片任务: {len(tasks_data)}, 动作: {action}")
        
        success_count = 0
        fail_count = 0

        comfyui_client = None
        if action == "regenerate":
            comfyui_client = ComfyUIClient()
            if not comfyui_client.ping():
                return jsonify(success=False, error="ComfyUI 当前不可用，请检查服务状态"), 503

        for item in tasks_data:
            task_id = item.get("task_id")
            client_version = item.get("version")
            task = ImageTask.query.get(task_id)
            if not task:
                fail_count += 1
                continue

            # 版本校验
            if client_version is not None and task.version != client_version:
                fail_count += 1
                logger.warning(f"Batch image review conflict: id={task_id}, c_v={client_version}, db_v={task.version}")
                continue

            try:
                if action == "approve":
                    task.status = "approved"
                    if task.image_path:
                        img_to_save = task.compressed_image_path if (task.is_need_compress and task.compressed_image_path) else task.image_path
                        if img_to_save.startswith(("http://", "https://")):
                            notify_url = img_to_save
                        else:
                            oss_base_url = cfg.OSS_BASE_URL.rstrip("/") + "/" if cfg.OSS_BASE_URL else ""
                            notify_url = oss_base_url + img_to_save if oss_base_url else None

                        if task.image_path == img_to_save:
                            upload_to_oss_task.delay(task.image_path, task.quiz_no, notify_url)
                        else:
                            upload_to_oss_task.delay(task.image_path)
                            
                        if task.is_need_compress and task.compressed_image_path:
                            if task.compressed_image_path == img_to_save:
                                upload_to_oss_task.delay(task.compressed_image_path, task.quiz_no, notify_url)
                            else:
                                upload_to_oss_task.delay(task.compressed_image_path)

                elif action == "reject":
                    task.status = "rejected"
                elif action == "regenerate":
                    task.status = "regenerated"
                    new_task = ImageTask(
                        group_id=task.group_id,
                        quiz_no=task.quiz_no,
                        quiz_name=task.quiz_name,
                        image_name=task.image_name,
                        prompt=task.prompt,
                        negative_prompt=task.negative_prompt,
                        image_width=task.image_width,
                        image_height=task.image_height,
                        sd_model_name=task.sd_model_name,
                        image_type=task.image_type,
                        is_need_compress=task.is_need_compress,
                        status="pending",
                    )
                    db.session.add(new_task)
                    db.session.flush() 
                    generate_image_task.apply_async(
                        args=[new_task.id, new_task.group_id, new_task.prompt,
                              new_task.negative_prompt, new_task.image_width,
                              new_task.image_height, new_task.sd_model_name],
                        countdown=2
                    )

                # 将同一个 quiz_no 下其他待审核状态（generated）的任务标记为已失效
                ImageTask.query.filter(
                    ImageTask.quiz_no == task.quiz_no,
                    ImageTask.id != task.id,
                    ImageTask.status == "generated"
                ).update({"status": "superseded"})
                
                # 清除锁信息
                task.locked_by = None
                task.locked_at = None

                db.session.commit()
                success_count += 1
            except StaleDataError:
                db.session.rollback()
                fail_count += 1
                logger.warning(f"Batch image review stale data: id={task_id}")
            except Exception as e:
                db.session.rollback()
                fail_count += 1
                logger.error(f"Batch image review failed: id={task_id}, error={e}")

        return jsonify(success=success_count > 0, success_count=success_count, fail_count=fail_count)
    except Exception as e:
        logger.exception(f"批量任务审核失败: {e}")
        db.session.rollback()
        return jsonify(success=False, error=str(e)), 500
    except Exception as e:
        logger.exception(f"批量任务审核失败: {e}")
        db.session.rollback()
        return jsonify(success=False, error=str(e)), 500


@image_bp.get("/tasks")
def get_tasks():
    """获取图片任务列表"""
    tasks = ImageTask.query.order_by(ImageTask.created_at.desc()).all()
    return jsonify([t.to_dict() for t in tasks])


@image_bp.get("/task/<task_id>")
def get_task_status(task_id):
    """查询图片任务状态"""
    task = AsyncResult(task_id, app=None)  # Celery app 需要从 extensions 导入
    response = {"task_id": task_id, "status": task.status, "info": None}
    if task.ready():
        response["info"] = "任务执行成功" if task.successful() else f"任务执行失败：{task.result}"
        if task.successful():
            response["result"] = task.result
    return jsonify(response)


@image_bp.post("/tasks/lock")
def lock_image_tasks():
    """锁定图片任务"""
    data = request.get_json(force=True) or {}
    task_ids = data.get("task_ids", [])
    reviewer_id = data.get("reviewer_id")

    if not task_ids or not reviewer_id:
        return jsonify(success=False, error="task_ids and reviewer_id are required"), 400

    try:
        now = datetime.now()
        tasks = ImageTask.query.filter(ImageTask.id.in_(task_ids)).all()
        
        locked_count = 0
        failed_tasks = []

        for task in tasks:
            # 如果没被锁定，或者锁已过期，或者是我自己锁定的，则允许锁定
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
        logger.exception(f"锁定任务失败: {e}")
        db.session.rollback()
        return jsonify(success=False, error=str(e)), 500


@image_bp.post("/tasks/unlock")
def unlock_image_tasks():
    """解锁图片任务"""
    data = request.get_json(force=True) or {}
    task_ids = data.get("task_ids", [])
    reviewer_id = data.get("reviewer_id")

    if not task_ids or not reviewer_id:
        return jsonify(success=False, error="task_ids and reviewer_id are required"), 400

    try:
        tasks = ImageTask.query.filter(
            ImageTask.id.in_(task_ids),
            ImageTask.locked_by == reviewer_id
        ).all()
        
        for task in tasks:
            task.locked_by = None
            task.locked_at = None

        db.session.commit()
        return jsonify(success=True, unlocked_count=len(tasks))
    except Exception as e:
        logger.exception(f"解锁任务失败: {e}")
        db.session.rollback()
        return jsonify(success=False, error=str(e)), 500
