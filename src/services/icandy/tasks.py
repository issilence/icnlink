# icandy_tool/services/icandy/tasks.py
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import os
import time

from src.api import ComfyUIClient
from src.services.icandy.extensions import db, celery_app, ImageTask, QuizTask, TTSTask
from src.core.logger import logger
from src.services.icandy.lark_notifier import LarkNotifier

from src.utils.snow_flake import Snowflake
from src.services.icandy.quiz_notification_service import QuizNotificationService
from src.services.icandy.icandy_quiz_create_client import ICandyQuizCreatorClient
from src.services.icandy.icandy_create_image_client import ICandyCreateImageClient
from src.services.icandy.utils.gpu_lock import gpu_serial_lock
from src.services.icandy.tts_client import tts_client

snowflake = Snowflake()
notifier = LarkNotifier()

_flask_app = None


def get_flask_app():
    global _flask_app
    if _flask_app is None:
        from src.services.icandy.app import create_app
        _flask_app = create_app()
    return _flask_app


def _append_error(task, error: str) -> None:
    """兼容 ImageTask / QuizTask：有 error_msg 就写，没有就退化到 progress_msg。"""
    if not task or not error:
        return

    if hasattr(task, "error_msg"):
        current = getattr(task, "error_msg", None) or ""
        setattr(task, "error_msg", (current + f" | {error}").strip(" |"))
    else:
        current = getattr(task, "progress_msg", None) or ""
        merged = (current + f" | 错误: {error}").strip(" |")
        setattr(task, "progress_msg", merged[:255])


@celery_app.task(bind=True, max_retries=3, default_retry_delay=300)
def generate_image_task(self, task_id: str, group_id: str, prompt: str, negative_prompt: str | None,
                        image_width: int, image_height: int, sd_model_name: str,) -> dict:
    app = get_flask_app()
    with app.app_context():
        def _update_db(status: str, progress: str = None, error: str = None, result: dict = None):
            try:
                task = ImageTask.query.get(task_id)
                if task:
                    task.status = status
                    if progress:
                        task.progress_msg = progress[:255]
                    if error:
                        _append_error(task, error)
                    if result:
                        task.image_path = result.get("image_path")
                        task.compressed_image_path = result.get("compressed_image_path")
                        task.image_size = result.get("original_size")
                        task.compressed_size = result.get("compressed_size")
                    db.session.commit()
            except Exception as e:
                logger.error("更新 ImageTask {} 状态失败: {}", task_id, e)
                db.session.rollback()

        try:
            _update_db("pending", "等待 GPU 资源...")
            
            # 获取 GPU 串行锁（关键：确保与 TTS 互斥）
            with gpu_serial_lock("comfy", task_id, timeout=300) as wait_time:
                _update_db("pending", f"获取 GPU 锁成功(等待 {wait_time:.1f}s)，正在提交到 ComfyUI...")
                
                task = ImageTask.query.get(task_id)
                log_prefix = f"[题目 {task.quiz_no} | {task.quiz_name}] " if task else ""
                comfyui_client = ComfyUIClient(log_prefix=log_prefix)
                
                image_filename = str(snowflake.generate())

                import copy
                import time
                workflow = copy.deepcopy(comfyui_client.MIMOSA_WORKFLOW)
                updates = {
                    "CLIP正向提示词": {"text": prompt},
                    "CLIP反向提示词": {"text": negative_prompt or "blurry, low quality"},
                    "空Latent图像": {"width": image_width, "height": image_height},
                    "K采样器": {"seed": int(time.time() * 1000) % 0xffffffffffffffff},
                }
                workflow = comfyui_client.update_workflow(workflow, updates, by="title")
                prompt_id = comfyui_client.submit_prompt(workflow)

                _update_db("pending", f"ComfyUI 生图中 (prompt_id={prompt_id[:8]}...)")
                prompt_history = comfyui_client.wait_for_completion(prompt_id)

                _update_db("pending", "正在下载并保存图片...")
                output_images = comfyui_client.extract_output_images(prompt_history)
                target_image = output_images[0]
                image_bytes = comfyui_client._fetch_image_bytes(
                    filename=target_image["filename"],
                    subfolder=target_image["subfolder"],
                    folder_type=target_image["type"],
                )

                _update_db("pending", "正在上传图片...")
                import os as _os
                from src.config.config import config as cfg
                base_name = comfyui_client._clean_filename(_os.path.splitext(image_filename)[0])
                ext = _os.path.splitext(target_image["filename"])[1].lstrip(".") or "png"

                if cfg.LSKY_BASE_URL:
                    image_path, compressed_image_path, original_size, compressed_size = comfyui_client.save_image_to_lsky(
                        image_bytes=image_bytes, base_name=base_name, ext=ext
                    )
                else:
                    image_path, compressed_image_path, original_size, compressed_size = comfyui_client.save_image_to_webdav(
                        image_bytes=image_bytes, base_name=base_name, group_id=group_id, ext=ext
                    )

                result = {
                    "prompt_id": prompt_id,
                    "image_path": image_path,
                    "compressed_image_path": compressed_image_path,
                    "original_size": original_size,
                    "compressed_size": compressed_size,
                    "gpu_wait_time_sec": round(wait_time, 2),
                }

                _update_db("generated", "已完成", result=result)
                return result

        except Exception as exc:
            logger.exception("ImageTask 失败, task_id={}", task_id)
            _update_db("failed", f"失败: {str(exc)[:100]}", error=str(exc))

            notifier.notify_task_result(
                task_name="图片生成任务",
                status="failed",
                error=f"ID: {task_id} | {str(exc)}"
            )
            raise self.retry(exc=exc)
        except BaseException as be:
            logger.error("ImageTask 被强制终止 (可能超时), task_id={}, error={}", task_id, be)
            _update_db("failed", "任务由于超时或系统原因被终止", error=str(be))
            raise be


@celery_app.task(name="upload_to_oss", bind=True, max_retries=3, default_retry_delay=60)
def upload_to_oss_task(self, image_path: str, quiz_no: str = None, notify_url: str = None) -> bool:
    """上传到 OSS (支持 WebDAV 路径或 HTTP URL) 并可选通知 API"""
    try:
        from src.config.config import config
        import requests
        import oss2
        from io import BytesIO
        from src.services.icandy.icandy_quiz_create_client import ICandyQuizCreatorClient

        auth = oss2.Auth(config.OSS_AK_ID if hasattr(config, "OSS_AK_ID") else config.OSS_ACCESS_KEY_ID,
                         config.OSS_AK_SECRET if hasattr(config, "OSS_AK_SECRET") else config.OSS_ACCESS_KEY_SECRET)
        bucket = oss2.Bucket(auth, config.OSS_ENDPOINT, config.OSS_BUCKET_NAME)

        if image_path.startswith(("http://", "https://")):
            source_type = "Lsky/URL" if "lsky" in image_path.lower() else "URL"
            logger.info(f"[OSS] 检测到 {source_type}，准备从网络同步到 OSS: {image_path}")
            resp = requests.get(image_path, timeout=60)
            resp.raise_for_status()
            image_bytes = resp.content

            oss_key = image_path.split("/")[-1]
            if quiz_no:
                oss_key = f"images/{datetime.now().strftime('%Y/%m')}/{quiz_no}/compressed_images/{oss_key}"

            bucket.put_object(oss_key, image_bytes)
            logger.info(f"[OSS] 从 {source_type} 同步到 OSS 成功: {oss_key}")

            oss_base_url = getattr(config, 'OSS_BASE_URL', '') or ''
            final_url = f"{oss_base_url.rstrip('/')}/{oss_key}" if oss_base_url else oss_key

            if quiz_no:
                api_client = ICandyQuizCreatorClient()
                api_client.upload_quiz_image(quiz_no, final_url)
                logger.info(f"[OSS] 触发 API 通知，题目：{quiz_no}，链接：{final_url}")
        else:
            from src.core.webdav_to_oss_helper import WebDAV2OSS
            from tqdm import tqdm
            logger.info(f"[OSS] 检测到 WebDAV 路径，准备同步到 OSS: {image_path}")
            web_dav_to_oss = WebDAV2OSS(
                dav_base_url=config.WEBDAV_URL,
                dav_user=config.WEBDAV_USER,
                dav_pwd=config.WEBDAV_PASSWORD,
                oss_endpoint=config.OSS_ENDPOINT,
                oss_bucket=config.OSS_BUCKET_NAME,
                oss_ak=config.OSS_AK_ID if hasattr(config, "OSS_AK_ID") else config.OSS_ACCESS_KEY_ID,
                oss_sk=config.OSS_AK_SECRET if hasattr(config, "OSS_AK_SECRET") else config.OSS_ACCESS_KEY_SECRET
            )
            with tqdm(unit="B", unit_scale=True, desc="上传") as bar:
                def progress_callback(consumed_bytes, total_bytes):
                    bar.total = total_bytes
                    bar.update(consumed_bytes - bar.n)

                etag = web_dav_to_oss.upload(image_path, image_path, progress_callback=progress_callback)
                logger.info(f"[OSS] WebDAV 同步到 OSS 完毕：{etag}")

                if quiz_no and notify_url:
                    api_client = ICandyQuizCreatorClient()
                    api_client.upload_quiz_image(quiz_no, notify_url)
                    logger.info(f"[OSS] 触发 API 通知，题目：{quiz_no}，链接：{notify_url}")
        return True
    except Exception as e:
        logger.exception(f"OSS上传或接口通知失败 (将重试): {image_path}")
        raise self.retry(exc=e)


def generate_and_upload_quiz(creator_icandy_quiz, quiz_infos):
    """
    生成并保存题目到待审核库。
    优化：批量预写所有 QuizTask(status=pending)，然后分发原子任务，彻底解决卡死和堆积。
    同时增加了同名题目标题的排重（剔除）逻辑。
    """
    snowflake = Snowflake()
    task_ids = []
    duplicate_count = 0

    if not quiz_infos:
        return 0, 0, 0, []

    # 1. 批量标题去重：提取非空标题并查重
    titles_to_check = [info.get('title') for info in quiz_infos if info.get('title')]
    existing_titles = set()
    if titles_to_check:
        try:
            from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient
            db_client = ICandyQuizDBClient()
            # 逐个检查题目标题在正式题目库(ks_quiz)中是否已经存在
            for title in set(titles_to_check):
                if db_client.check_quiz_exist("", title):
                    existing_titles.add(title)
        except Exception as e:
            logger.error(f"标题查重失败: {e}")

    # 2. 本次任务去重及数据准备
    filtered_quiz_infos = []
    seen_titles_in_batch = set()
    for info in quiz_infos:
        title = info.get('title', '')
        if title and (title in existing_titles or title in seen_titles_in_batch):
            duplicate_count += 1
            continue
        if title:
            seen_titles_in_batch.add(title)
        filtered_quiz_infos.append(info)

    for quiz_info in filtered_quiz_infos:
        try:
            quiz_no = quiz_info.get('quiz_no') or str(snowflake.generate())
            quiz_info['quiz_no'] = quiz_no
            title = quiz_info.get('title', '')
            quiz_type = quiz_info.get('quiz_type', '5')
            prompt = creator_icandy_quiz._build_prompt(quiz_info)

            task = QuizTask.query.filter_by(quiz_no=quiz_no).first()
            if not task:
                task = QuizTask(
                    quiz_no=quiz_no,
                    title=title,
                    quiz_type=quiz_type,
                    prompt=prompt,
                    generated_json=None,
                    status="pending",
                    progress_msg="排队中..."
                )
                db.session.add(task)
            else:
                task.status = "pending"
                task.progress_msg = "等待重新生成..."
                task.prompt = prompt
                task.title = title

            db.session.flush()
            task_ids.append((task.id, quiz_info))
        except Exception as e:
            logger.error(f"预写 QuizTask 失败: {e}")

    try:
        db.session.commit()
    except Exception as e:
        logger.error(f"批量预写 QuizTask 提交失败: {e}")
        db.session.rollback()
        return 0, len(filtered_quiz_infos), duplicate_count, [str(e)]

    for tid, info in task_ids:
        async_generate_single_quiz_item_task.delay(tid, info)

    return len(task_ids), 0, duplicate_count, []


@celery_app.task(name='icandy_tasks.async_generate_single_quiz_item_task', bind=True, max_retries=2)
def async_generate_single_quiz_item_task(self, task_id: str, quiz_info: dict):
    app = get_flask_app()
    with app.app_context():
        task = QuizTask.query.get(task_id)
        if not task:
            return

        try:
            task.status = "pending"
            task.progress_msg = "正在调用 LLM 思考中..."
            db.session.commit()

            creator_icandy_quiz = ICandyQuizCreatorClient()
            shuffled_content, raw_content, error_msg = creator_icandy_quiz.process_quiz(quiz_info)

            if error_msg:
                raise ValueError(error_msg)

            if task.generated_json or task.error_msg:
                from datetime import datetime
                history_record = {
                    "title": task.title,
                    "prompt": task.prompt,
                    "status": task.status,
                    "generated_json": task.generated_json,
                    "error_msg": task.error_msg,
                    "recorded_at": task.updated_at.isoformat() if isinstance(task.updated_at, datetime) else str(task.updated_at)
                }
                history_list = list(task.history_json or [])
                history_list.append(history_record)
                task.history_json = history_list

            task.status = "pending_review"
            task.progress_msg = "已生成，待审核"
            task.generated_json = shuffled_content
            task.error_msg = None
            db.session.commit()

        except Exception as e:
            logger.error(f"生成题目卡片 {task_id} 失败: {e}")
            task.status = "failed"
            task.error_msg = str(e)
            task.progress_msg = "生成出现异常"
            task.retry_count = (task.retry_count or 0) + 1
            db.session.commit()

            if "LLM" in str(e) or "超时" in str(e):
                try:
                    raise self.retry(exc=e, countdown=30)
                except self.MaxRetriesExceededError:
                    task.progress_msg = "生成出现异常(已达重试上限)"
                    db.session.commit()
                    return {"status": "failed", "error": "Max retries exceeded"}
        except BaseException as be:
            task.status = "failed"
            task.error_msg = f"任务被强制终止: {str(be)}"
            db.session.commit()
            raise be


@celery_app.task(name='icandy_tasks.async_generate_quiz')
def async_generate_quiz(quiz_infos):
    app = get_flask_app()
    with app.app_context():
        try:
            creator_icandy_quiz = ICandyQuizCreatorClient()
            success, fail, duplicate, errors = generate_and_upload_quiz(creator_icandy_quiz, quiz_infos)

            notifier.notify_batch_summary(
                task_name="批量题目生成任务",
                total_count=len(quiz_infos),
                success_count=success,
                duplicate_count=duplicate,
                fail_count=fail,
                errors=errors
            )
            return {"status": "complete", "details": {"success": success, "fail": fail, "duplicate": duplicate}}
        except Exception as e:
            notifier.notify_task_result(task_name="批量题目生成任务", status="failed", error=str(e))
            raise e


@celery_app.task(name='icandy_tasks.async_inbound_quiz_task')
def async_inbound_quiz_task(quiz_task_id: str, is_fast: bool = False):
    app = get_flask_app()
    with app.app_context():
        try:
            task = QuizTask.query.get(quiz_task_id)
            if not task or task.status not in ["pending_review", "approved"]:
                return {"status": "ignored", "message": "该任务不可入库"}

            creator_icandy_quiz = ICandyQuizCreatorClient()
            quiz_info = {
                "quiz_no": task.quiz_no,
                "title": task.title,
                "quiz_type": task.quiz_type
            }

            if creator_icandy_quiz.submit_quiz(quiz_info, task.generated_json):
                task.status = "approved"
                task.progress_msg = "入库成功"
                db.session.commit()

                return {"status": "complete", "message": f"题目 {task.quiz_no} 入库成功"}
            else:
                task.status = "failed"
                task.error_msg = "推送 API 失败，请检查配置或网络"
                task.progress_msg = "入库失败"
                db.session.commit()
                return {"status": "failed", "message": f"题目 {task.quiz_no} 推送API失败"}
        except Exception as e:
            logger.error(f"入库并级联生成图片失败: {e}")
            raise e


@celery_app.task(name='icandy_tasks.async_generate_prompt_and_image_task', bind=True)
def async_generate_prompt_and_image_task(self, task_id: str, quiz_no: str, image_width: int, image_height: int, sd_model_name: str) -> dict:
    app = get_flask_app()
    with app.app_context():
        try:
            logger.info(f"开始执行异步提示词生成任务: task_id={task_id}, quiz_no={quiz_no}")

            from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient
            db_client = ICandyQuizDBClient()
            logger.info(f"题目 {quiz_no}: 尝试从数据库获取提示词...")
            prompt, negative_prompt = db_client.get_quiz_prompt(quiz_no)

            if prompt:
                logger.info(f"题目 {quiz_no}: 成功从数据库获取提示词")
            else:
                logger.info(f"题目 {quiz_no}: 数据库未找到提示词，准备调用 LLM 异步生成...")
                prompt_creator = ICandyCreateImageClient()
                prompt, negative_prompt = prompt_creator.generate_prompt(quiz_no)

                if not prompt:
                    logger.error(f"题目 {quiz_no}: 自动生成提示词失败 (prompt 为空)")
                    raise ValueError(f"题目 {quiz_no} 自动生成提示词失败")

                logger.info(f"题目 {quiz_no}: LLM 提示词生成成功")

            task = ImageTask.query.get(task_id)
            if not task:
                logger.error(f"ImageTask {task_id} 未找到")
                return {"status": "failed", "error": f"Task {task_id} not found"}

            task.prompt = prompt
            task.negative_prompt = negative_prompt
            db.session.commit()
            logger.info(f"ImageTask {task_id} 数据库更新完成 (prompt已填入)")

            logger.info(f"提示词生成成功，开始生成图片: task_id={task_id}")
            generate_image_task.delay(
                task_id=task.id,
                group_id=task.group_id,
                prompt=task.prompt,
                negative_prompt=task.negative_prompt,
                image_width=task.image_width,
                image_height=task.image_height,
                sd_model_name=task.sd_model_name
            )
            return {"status": "prompt_generated", "message": "Prompt generated, image task queued"}
        except Exception as exc:
            logger.exception("异步生成提示词及图片链式任务失败, task_id={}", task_id)
            task = ImageTask.query.get(task_id)
            if task:
                task.status = "failed"
                _append_error(task, str(exc))
                db.session.commit()

            notifier.notify_task_result(
                task_name="提示词+图片异步生成",
                status="failed",
                error=f"ID: {task_id} | {str(exc)}"
            )
            raise self.retry(exc=exc, countdown=60, max_retries=2)


@celery_app.task(name='icandy_tasks.send_quiz_notice_task')
def send_quiz_notice_task(chat_id: str | None = None):
    app = get_flask_app()
    with app.app_context():
        try:
            service = QuizNotificationService()
            service.send_notice_by_realtime_data(chat_id)
            return {"status": "complete", "message": "实时通知发送完成"}
        except Exception as e:
            notifier.notify_task_result(task_name="发送测验实时数据通知", status="failed", error=str(e))
            raise e


@celery_app.task(name='icandy_tasks.send_income_notice_task')
def send_income_notice_task(chat_id: str | None = None):
    app = get_flask_app()
    with app.app_context():
        try:
            service = QuizNotificationService()
            service.send_income_notice(chat_id)
            return {"status": "complete", "message": "收入通知发送完成"}
        except Exception as e:
            notifier.notify_task_result(task_name="发送收入通知", status="failed", error=str(e))
            raise e


@celery_app.task(name='icandy_tasks.auto_generate_images_for_pending_quizzes')
def auto_generate_images_for_pending_quizzes():
    app = get_flask_app()
    with app.app_context():
        try:
            comfyui_client = ComfyUIClient()
            if not comfyui_client.ping():
                logger.info("[AutoCapture] ComfyUI 离线, 跳过本轮抓取")
                return {"status": "skipped", "reason": "ComfyUI offline"}

            from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient
            db_client = ICandyQuizDBClient()
            quizzes = db_client.get_no_image_quiznos()
            if not quizzes:
                logger.info("[AutoCapture] 没有待配图题目")
                return {"status": "complete", "message": "No pending quizzes"}

            from datetime import timedelta
            two_hours_ago = datetime.now() - timedelta(hours=2)
            
            # 同时过滤：未成功的 (pending/processing)、以及最近 2 小时内尝试过但失败的 (failed)、以及已成功但还没刷新的 (generated)
            processing_quiz_nos = ImageTask.query.filter(
                (ImageTask.status.in_(["pending", "processing", "generated"])) |
                ((ImageTask.status == "failed") & (ImageTask.updated_at > two_hours_ago))
            ).with_entities(ImageTask.quiz_no).all()
            processing_set = {q[0] for q in processing_quiz_nos}

            from src.config.config import config as cfg
            count = 0
            for quiz_no, quiz_name in quizzes:
                if quiz_no in processing_set:
                    continue

                task = ImageTask(
                    group_id=snowflake.generate(),
                    quiz_no=quiz_no,
                    quiz_name=quiz_name,
                    image_name=quiz_no,
                    sd_model_name=cfg.SD_MODEL_NAME,
                    image_width=512,
                    image_height=512,
                    prompt="PENDING_PROMPT",
                    status="pending"
                )
                db.session.add(task)
                db.session.commit()

                async_generate_prompt_and_image_task.delay(
                    task.id, task.quiz_no, task.image_width, task.image_height, task.sd_model_name
                )
                count += 1
                if count >= 10:
                    break

            if count > 0:
                logger.info(f"[AutoCapture] 自动触发了 {count} 个配图任务")
            return {"status": "complete", "triggered_count": count}
        except Exception as e:
            logger.exception(f"[AutoCapture] 自动抓取配图逻辑异常: {e}")
            raise e


@celery_app.task(name='icandy_tasks.reset_stale_tasks')
def reset_stale_tasks():
    from datetime import datetime, timedelta
    from src.services.icandy.extensions import get_beijing_time
    app = get_flask_app()
    with app.app_context():
        try:
            now = get_beijing_time().replace(tzinfo=None)
            logger.info(f"[StaleReset] 开始扫描超时任务... 当前时间: {now}")

            stale_images = ImageTask.query.filter(
                ImageTask.status.in_(["pending", "processing"]),
                ImageTask.updated_at < (now - timedelta(minutes=20)),
            ).all()

            reset_img_count = 0
            for task in stale_images:
                reset_img_count += 1
                logger.warning(f"[StaleReset] 发现超时图片任务: id={task.id}, quiz_no={task.quiz_no}, status={task.status}, updated_at={task.updated_at}")

                task.status = "failed"
                task.progress_msg = "检测到任务长时间无响应，已自动重置"
                _append_error(task, f"[AUTO-RESET] at {now}")
                task.retry_count = (task.retry_count or 0) + 1
                db.session.flush()

                if task.retry_count <= 3:
                    logger.info(f"[StaleReset] 自动重试图片任务: id={task.id}")
                    if not task.prompt or task.prompt == "PENDING_PROMPT":
                        async_generate_prompt_and_image_task.apply_async(
                            args=[task.id, task.quiz_no, task.image_width, task.image_height, task.sd_model_name],
                            countdown=2
                        )
                    else:
                        generate_image_task.apply_async(
                            args=[task.id, task.group_id, task.prompt,
                                  task.negative_prompt, task.image_width,
                                  task.image_height, task.sd_model_name],
                            countdown=2
                        )
                else:
                    logger.error(f"[StaleReset] 图片任务重试次数已达上限: id={task.id}")

            stale_quizzes = QuizTask.query.filter(
                QuizTask.status == "pending",
                QuizTask.updated_at < (now - timedelta(minutes=30)),
            ).all()

            reset_quiz_count = 0
            for task in stale_quizzes:
                reset_quiz_count += 1
                logger.warning(f"[StaleReset] 发现超时题目任务: id={task.id}, quiz_no={task.quiz_no}, updated_at={task.updated_at}")

                task.status = "failed"
                task.progress_msg = "生成超时，已重置结果"
                task.error_msg = (task.error_msg or "") + f" | [AUTO-RESET] at {now}"
                task.retry_count = (task.retry_count or 0) + 1
                db.session.flush()

                if task.retry_count <= 2:
                    logger.info(f"[StaleReset] 自动重试题目任务: id={task.id}")
                    quiz_info = {
                        "quiz_no": task.quiz_no,
                        "title": task.title,
                        "quiz_type": task.quiz_type,
                        "custom_prompt": task.prompt
                    }
                    async_generate_single_quiz_item_task.apply_async(args=[task.id, quiz_info], countdown=2)

            # 3. 扫描并重置超时的 TTS 任务 (TTSTask)
            stale_tts = TTSTask.query.filter(
                TTSTask.status == "pending",
                TTSTask.updated_at < (now - timedelta(minutes=15)),
            ).all()

            reset_tts_count = 0
            for task in stale_tts:
                reset_tts_count += 1
                logger.warning(f"[StaleReset] 发现超时 TTS 任务: id={task.id}, text_len={len(task.text or '')}, updated_at={task.updated_at}")
                task.status = "failed"
                task.error_msg = (task.error_msg or "") + f" | [AUTO-RESET] 任务超时未响应 at {now}"
                db.session.flush()

            db.session.commit()
            logger.info(f"[StaleReset] 扫描完成。重置图片任务: {reset_img_count}, 重置题目任务: {reset_quiz_count}, 重置 TTS 任务: {reset_tts_count}")
            return {"reset_images": reset_img_count, "reset_quizzes": reset_quiz_count, "reset_tts": reset_tts_count}
        except Exception as e:
            logger.exception(f"[StaleReset] 异常: {e}")
            db.session.rollback()
            raise e


# ── Qwen3-TTS 任务 ──────────────────────────────────────

@celery_app.task(name='icandy_tasks.generate_qwen3_tts', bind=True, max_retries=3, default_retry_delay=60)
def generate_qwen3_tts(self, payload: dict) -> dict:
    """
    Qwen3-TTS 语音合成任务
    
    Args:
        payload: {
            "text": "待合成文本",
            "voice": "default",  # 音色
            "format": "wav",     # 输出格式
            "sample_rate": 24000,
            "request_id": "业务请求ID",
            "out_key": "输出路径标识"
        }
    
    Returns:
        dict: {
            "status": "success/failed",
            "audio_url": "可访问URL",
            "local_path": "本地路径",
            "duration_sec": 音频时长,
            "lock_wait_ms": 锁等待时间,
            "gpu_used": True/False
        }
    """
    app = get_flask_app()
    with app.app_context():
        task_id = self.request.id
        text = payload.get("text", "")
        voice = payload.get("voice", "default")
        output_format = payload.get("format", "wav")
        sample_rate = payload.get("sample_rate", 24000)
        request_id = payload.get("request_id", "")
        out_key = payload.get("out_key", "")
        
        if not text:
            return {"status": "failed", "error": "text 不能为空"}
        
        try:
            logger.info(f"[TTS] 任务开始 | task_id={task_id} | request_id={request_id} | text_len={len(text)}")
            
            # 获取数据库记录（可选）
            db_task_id = payload.get("db_task_id")
            ref_audio = payload.get("ref_audio")
            
            # 如果 ref_audio 是 WebDAV 相对路径（之前已保存），则下载并转回 base64 给 API 发送
            if ref_audio and not str(ref_audio).startswith("data:audio/") and "/" in str(ref_audio) and not str(ref_audio).startswith("http"):
                try:
                    from src.core.webdav_helper import WebDAVClient
                    import base64
                    from src.config.config import config as cfg
                    
                    dav_client = WebDAVClient(
                        base_url=cfg.WEBDAV_URL,
                        username=cfg.WEBDAV_USER,
                        password=cfg.WEBDAV_PASSWORD,
                    )
                    logger.info(f"[TTS] 正在从 WebDAV 加载参考音频: {ref_audio} | URL={cfg.WEBDAV_URL} | User={cfg.WEBDAV_USER}")
                    
                    try:
                        buffer = dav_client.download_to_memory(ref_audio)
                        audio_bytes = buffer.getvalue()
                        # 自动推断扩展名 (处理多点后缀情况)
                        suffix = Path(ref_audio).suffix.lower()
                        ext = suffix.lstrip('.') if suffix else "wav"
                        # 简单的 mime 映射
                        mime_type = "mpeg" if ext == "mp3" else ext
                        
                        ref_audio_b64 = base64.b64encode(audio_bytes).decode('utf-8')
                        ref_audio = f"data:audio/{mime_type};base64,{ref_audio_b64}"
                        logger.info(f"[TTS] WebDAV 转换 Base64 成功 | len={len(ref_audio)}")
                    except Exception as download_err:
                        # 如果加载失败，不能继续下传路径字符串，直接抛出异常让任务进入失败流程
                        error_detail = f"无法从 WebDAV 下载参考音频 [{ref_audio}]: {str(download_err)}"
                        logger.error(f"[TTS] {error_detail}")
                        raise ValueError(error_detail)
                except ValueError:
                    raise
                except Exception as e:
                    logger.error(f"[TTS] 处理参考音频逻辑异常: {e}")
                    raise ValueError(f"处理参考音频失败: {e}")
            
            # 获取 GPU 串行锁（关键：确保与 Comfy 互斥）
            with gpu_serial_lock("tts", task_id, timeout=300, lock_ttl=300) as wait_time:
                logger.info(f"[TTS] 获取 GPU 锁成功 | 等待 {wait_time:.2f}s")
                
                # 容错处理：克隆模式下如果确实没传 ref_text，则降级为 x_vector_only=True 模式以防后端报错
                final_mode = payload.get("mode", "custom")
                final_ref_text = payload.get("ref_text")
                final_x_vector = payload.get("x_vector_only", False)
                
                if final_mode == 'clone' and not final_ref_text:
                    logger.warning("[TTS] 检测到克隆模式但缺失 ref_text，自动降级为 x_vector_only=True 模式")
                    final_x_vector = True
                
                # 转换参考音频为 Base64（解决跨服务文件读取问题）
                ref_audio_payload = ref_audio
                if ref_audio and os.path.exists(str(ref_audio)) and not str(ref_audio).startswith("data:"):
                    try:
                        import base64
                        with open(str(ref_audio), "rb") as f:
                            audio_data = f.read()
                            ext = str(ref_audio).split('.')[-1].lower()
                            mime = f"audio/{ext}" if ext in ["wav", "mp3"] else "audio/wav"
                            base64_str = base64.b64encode(audio_data).decode("utf-8")
                            ref_audio_payload = f"data:{mime};base64,{base64_str}"
                            logger.info(f"[TTS Task] 已将本地参考音频转为 Base64 发送: {ref_audio}")
                    except Exception as e:
                        logger.error(f"[TTS Task] 参考音频转 Base64 失败: {e}")

                # 执行 TTS 生成
                output_path, metadata = tts_client.generate(
                    text=text,
                    mode=final_mode,
                    voice=voice,
                    output_format=output_format,
                    sample_rate=sample_rate,
                    instruct=payload.get("instruct"),
                    ref_audio=ref_audio_payload, # 使用处理后的 base64
                    ref_text=final_ref_text,
                    x_vector_only=final_x_vector,
                    return_timestamps=payload.get("return_timestamps", False),
                    speed=payload.get("speed", 1.0)
                )
                
                if output_path is None:
                    error_msg = metadata.get("error", "未知错误") if metadata else "生成失败"
                    logger.error(f"[TTS] 生成失败 | task_id={task_id} | error={error_msg}")
                    if db_task_id:
                        try:
                            from src.services.icandy.extensions import TTSTask, db
                            # 增强稳定性：刷新 session
                            db.session.expire_all()
                            tts_task = TTSTask.query.get(db_task_id)
                            if tts_task:
                                tts_task.status = "failed"
                                tts_task.error_msg = error_msg
                                db.session.commit()
                                logger.info(f"[TTS] 数据库状态更新成功 | db_id={db_task_id} | status=failed")
                            else:
                                logger.warning(f"[TTS] 更新状态失败：未找到记录 | db_id={db_task_id}")
                        except Exception as e: 
                            logger.error(f"[TTS] 更新数据库状态异常 (FAIL阶段): {e}")
                            db.session.rollback()
                    raise ValueError(error_msg)
                
                # 任务完成后调用卸载
                tts_client.unload()

            # GPU 锁已释放，在锁外执行 I/O 操作
            webdav_path = ""
            from src.config.config import config as cfg
            if output_path and getattr(cfg, 'WEBDAV_URL', None):
                try:
                    from src.core.webdav_helper import WebDAVClient
                    from datetime import datetime
                    dav_client = WebDAVClient(
                        base_url=cfg.WEBDAV_URL,
                        username=cfg.WEBDAV_USER,
                        password=cfg.WEBDAV_PASSWORD,
                    )
                    current_month = datetime.now().strftime("%Y/%m")
                    filename = Path(output_path).name
                    base_folder = (getattr(cfg, 'WEBDAV_TTS_BASE_FOLDER', 'tts') or "tts").strip("/")
                    tts_base_path = f"{base_folder}/archive/{current_month}"

                    logger.info(f"[TTS] 准备上传至 WebDAV: {tts_base_path}")
                    dav_client.mkdir(tts_base_path, create_parents=True)

                    dst_path = f"{tts_base_path}/{filename}"
                    with open(output_path, "rb") as f:
                        dav_client.upload_fileobj(f, dst_path)

                    logger.info(f"[TTS] WebDAV 上传完成: {dst_path}")
                    webdav_path = dst_path
                except Exception as upload_err:
                    logger.error(f"[TTS] WebDAV 上传失败: {upload_err}")
                
                import urllib.parse
                # 构建结果 (对路径参数进行 URL 编码)
                audio_filename = Path(output_path).name
                proxy_url = f"/api/tts/download/{audio_filename}"
                if webdav_path:
                    encoded_path = urllib.parse.quote(webdav_path)
                    proxy_url += f"?path={encoded_path}"

                result = {
                    "status": "success",
                    "local_path": output_path,
                    "audio_url": proxy_url,
                    "webdav_path": webdav_path,
                    "duration_sec": metadata.get("duration_sec", 0),
                    "text_length": metadata.get("text_length", 0),
                    "generate_time_sec": metadata.get("generate_time_sec", 0),
                    "timestamps": metadata.get("timestamps"),
                    "lock_wait_ms": round(wait_time * 1000, 2),
                    "gpu_used": True,
                    "request_id": request_id,
                    "out_key": out_key,
                }
                
                # 更新数据库记录 (增强稳定性：重新获取并显式提交)
                if db_task_id:
                    try:
                        from src.services.icandy.extensions import TTSTask, db
                        
                        # 核心点：清理当前 session 中的该对象缓存，重新查询最新状态
                        db.session.expire_all()
                        tts_task = TTSTask.query.get(db_task_id)
                        
                        if tts_task:
                            tts_task.status = "success"
                            tts_task.audio_path = webdav_path
                            tts_task.local_path = output_path
                            tts_task.model_id = metadata.get("model_id")
                            tts_task.duration_sec = result["duration_sec"]
                            tts_task.generate_time_sec = result["generate_time_sec"]
                            
                            # 安全检查：只有数据库模型有此字段时才更新
                            if hasattr(tts_task, 'timestamps'):
                                tts_task.timestamps = result.get("timestamps")
                            
                            db.session.commit()
                            logger.info(f"[TTS] 数据库记录更新成功 | db_id={db_task_id} | status=success")
                        else:
                            logger.warning(f"[TTS] 未找到对应的数据库记录 | db_id={db_task_id}")
                    except Exception as db_err:
                        logger.error(f"[TTS] 更新数据库记录失败 (SUCCESS阶段): {db_err}")
                        db.session.rollback()

                logger.info(f"[TTS] 任务完成 | task_id={task_id} | duration={result['duration_sec']}s")
                return result
                
        except TimeoutError as te:
            logger.error(f"[TTS] 获取 GPU 锁超时 | task_id={task_id} | {te}")
            notifier.notify_task_result(
                task_name="TTS 语音合成",
                status="failed",
                error=f"ID: {task_id} | GPU 锁等待超时"
            )
            raise self.retry(exc=te, countdown=30)
            
        except Exception as e:
            logger.exception(f"[TTS] 任务异常 | task_id={task_id}")
            # 确保模型卸载
            try:
                tts_client.unload()
            except:
                pass
            
            # 判断是否为不可恢复的环境错误或特定业务错误，避免盲目重试
            error_str = str(e).lower()
            non_retriable_keywords = [
                "ffmpeg", "no such file", "invalid", "not found", "缺少", "argument",
                "support", "model", "tokenizer", "checkpoint", "configuration", "404", "500"
            ]
            if any(k in error_str for k in non_retriable_keywords):
                logger.error(f"[TTS] 检测到永久性错误，停止重试 | task_id={task_id} | error={e}")
                return {"status": "failed", "error": f"永久性错误: {str(e)}", "retriable": False}

            notifier.notify_task_result(
                task_name="TTS 语音合成",
                status="failed",
                error=f"ID: {task_id} | {str(e)}"
            )
            raise self.retry(exc=e)
