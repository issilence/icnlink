#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""iCandy 统一服务入口 - 重构版"""
from __future__ import annotations

import requests as http_requests
from flask import Flask, Response, jsonify, render_template, request, stream_with_context
from flask_cors import CORS

from src.config.config import config as cfg
from src.core.logger import logger
from src.services.icandy.extensions import db, celery_app
from src.services.icandy.routes.distribution import create_ks_distribution_plan
import time


# ── 应用工厂 ──────────────────────────────────────
def create_app() -> Flask:
    """应用工厂函数"""
    app = Flask(__name__)

    # JSON 配置
    app.config["JSON_AS_ASCII"] = False
    if hasattr(app, "json"):
        app.json.ensure_ascii = False

    # 数据库配置
    app.config["SQLALCHEMY_DATABASE_URI"] = (
        f"mysql+pymysql://{cfg.LOCAL_MYSQL_USER}:{cfg.LOCAL_MYSQL_PASSWORD}"
        f"@{cfg.LOCAL_MYSQL_HOST}:{cfg.LOCAL_MYSQL_PORT}/{cfg.LOCAL_MYSQL_DB}"
        f"?charset={cfg.MYSQL_CHARSET}"
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    # SQLAlchemy 连接池配置
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_size": 10,
        "pool_recycle": 3600,
        "pool_pre_ping": True,
        "max_overflow": 20,
    }

    # Celery 配置（从配置文件读取）
    app.config.update(
        CELERY_BROKER_URL=f"redis://default:{cfg.REDIS_PASSWORD}@{cfg.REDIS_HOST}:{cfg.REDIS_PORT}/{cfg.REDIS_DB}",
        result_backend=f"redis://default:{cfg.REDIS_PASSWORD}@{cfg.REDIS_HOST}:{cfg.REDIS_PORT}/{cfg.REDIS_DB}",
    )

    db.init_app(app)
    init_celery(app)
    CORS(app)

    register_routes(app)
    return app


def init_celery(app: Flask) -> None:
    """初始化 Celery 实例"""
    from kombu import Queue

    celery_app.conf.task_queues = (
        Queue('celery', routing_key='celery'),
        Queue('qwen3_tts', routing_key='qwen3_tts'),
    )
    celery_app.conf.task_default_queue = 'celery'
    celery_app.conf.task_default_routing_key = 'celery'
    celery_app.conf.task_routes = {
        'icandy_tasks.generate_qwen3_tts': {
            'queue': 'qwen3_tts',
            'routing_key': 'qwen3_tts',
        },
    }
    
    celery_app.conf.update(
        broker_url=app.config["CELERY_BROKER_URL"],
        result_backend=app.config["result_backend"],
        broker_transport_options={"global_keyprefix": "icandy_tasks:"},
        result_backend_transport_options={"global_keyprefix": "icandy_tasks:"},
        result_expires=60 * 30,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        worker_concurrency=getattr(cfg, 'CELERY_WORKER_CONCURRENCY', 4),
        task_soft_time_limit=getattr(cfg, 'CELERY_TASK_TIMEOUT', 600),
        task_time_limit=getattr(cfg, 'CELERY_TASK_HARD_TIMEOUT', 900),
        task_default_retry_delay=60,
        task_max_retries=3,
        include=["src.services.icandy.tasks"],
        beat_schedule={
            # 每 5 分钟扫描并重置超时卡死的任务
            "reset-stale-tasks-every-5-min": {
                "task": "icandy_tasks.reset_stale_tasks",
                "schedule": 60 * 5,
            },
            # 每 10 分钟自动报取待配图题目
            "auto-generate-images-every-10-min": {
                "task": "icandy_tasks.auto_generate_images_for_pending_quizzes",
                "schedule": 60 * 10,
            },
        },
        timezone="Asia/Shanghai",
    )

    class ContextTask(celery_app.Task):
        def __call__(self, *args, **kwargs):
            with app.app_context():
                return self.run(*args, **kwargs)

    celery_app.Task = ContextTask


# ── 路由注册 ──────────────────────────────────────
def register_routes(app: Flask) -> None:
    """注册所有路由模块"""

    # 页面路由
    from src.services.icandy.routes import image_bp, quiz_bp, distribution_bp, notify_bp

    @app.get("/quiz_review")
    def quiz_review_index():
        from src.services.icandy.extensions import QuizTask
        all_tasks = (
            QuizTask.query
            .filter(QuizTask.status.in_(["pending_review", "failed"]))
            .order_by(QuizTask.created_at.desc())
            .all()
        )
        
        # 过滤同一 quiz_no，只保留最新的一条展示
        unique_tasks = []
        seen_quiz_nos = set()
        for task in all_tasks:
            if task.quiz_no not in seen_quiz_nos:
                unique_tasks.append(task)
                seen_quiz_nos.add(task.quiz_no)
                
        # 获取正在生成中的任务展示
        processing_tasks = (
            QuizTask.query
            .filter_by(status="pending")
            .order_by(QuizTask.created_at.desc())
            .all()
        )
        
        return render_template("quiz_review.html", tasks=unique_tasks, processing_tasks=processing_tasks)

    @app.get("/tts_console")
    def tts_console():
        """渲染 TTS 合成控制台页面"""
        return render_template("tts_console.html")

    @app.get("/api/tts/download/<filename>")
    def download_tts_file(filename):
        """提供 TTS 音频文件下载/在线试听 (从 WebDAV 代理获取，支持 Range 请求)"""
        import requests
        from flask import Response, stream_with_context, request
        from src.config.config import config as cfg
        from datetime import datetime
        
        # 允许通过 query 参数指定完整路径，否则默认使用当前月份路径
        webdav_path = request.args.get("path")
        if not webdav_path:
            current_month = datetime.now().strftime("%Y/%m")
            base_folder = (getattr(cfg, 'WEBDAV_TTS_BASE_FOLDER', 'tts') or "tts").strip("/")
            webdav_path = f"{base_folder}/{current_month}/{filename}"
        
        # 构造 WebDAV 完整下载 URL (对包含中文的路径进行编码，解决转义问题)
        import urllib.parse
        encoded_webdav_path = urllib.parse.quote(webdav_path.lstrip('/'))
        dav_url = f"{cfg.WEBDAV_URL.rstrip('/')}/{encoded_webdav_path}"
        
        try:
            # 准备请求头（透传 Range 头）
            headers = {}
            if "Range" in request.headers:
                headers["Range"] = request.headers.get("Range")
                logger.debug(f"[TTS Proxy] 转发 Range 请求: {headers['Range']}")

            # 向 WebDAV 服务器发起请求
            auth = (cfg.WEBDAV_USER, cfg.WEBDAV_PASSWORD)
            resp = requests.get(dav_url, auth=auth, headers=headers, stream=True, timeout=15)
            
            if resp.status_code not in [200, 206]:
                logger.error(f"[TTS Proxy] 从 WebDAV 获取音频失败: HTTP {resp.status_code} | URL: {dav_url}")
                return f"Audio Not Found: {resp.status_code}", 404
                
            # 准备响应头：透传 WebDAV 返回的关键头信息
            excluded_headers = ['content-encoding', 'content-length', 'transfer-encoding', 'connection']
            proxy_headers = [
                (name, value) for (name, value) in resp.raw.headers.items()
                if name.lower() not in excluded_headers
            ]
            # 显式设置 content-length 和 content-type (根据后缀推断，增加鲁棒性)
            cl = resp.headers.get('Content-Length')
            if cl:
                proxy_headers.append(('Content-Length', cl))
            
            ct = resp.headers.get('Content-Type')
            if not ct or ct == 'application/octet-stream':
                if filename.endswith('.mp3'): ct = 'audio/mpeg'
                elif filename.endswith('.wav'): ct = 'audio/wav'
                else: ct = 'audio/wav'
            proxy_headers.append(('Content-Type', ct))

            # 手机端播放（尤其是 Safari）需要显式支持分段请求声明
            proxy_headers.append(('Accept-Ranges', 'bytes'))
            
            # 处理文件名编码，防止响应头中包含中文导致 UnicodeEncodeError (latin-1)
            safe_filename = urllib.parse.quote(filename)
            if "download" in request.args:
                proxy_headers.append(('Content-Disposition', f'attachment; filename="{safe_filename}"; filename*=UTF-8\'\'{safe_filename}'))
            else:
                proxy_headers.append(('Content-Disposition', f'inline; filename="{safe_filename}"; filename*=UTF-8\'\'{safe_filename}'))

            # 实现分段流式转发
            def generate():
                for chunk in resp.iter_content(chunk_size=16384):
                    yield chunk
            
            return Response(
                stream_with_context(generate()), 
                status=resp.status_code, 
                headers=dict(proxy_headers)
            )
            
        except Exception as e:
            logger.error(f"[TTS Proxy] Proxy 异常: {e}")
            return str(e), 500

    @app.get("/")
    def index():
        from src.services.icandy.extensions import ImageTask
        pending_tasks = ImageTask.query.filter_by(status="generated").order_by(ImageTask.created_at.desc()).all()
        
        # 过滤同一 quiz_no，只保留最新的一条展示
        unique_tasks = []
        seen_quiz_nos = set()
        for task in pending_tasks:
            if task.quiz_no not in seen_quiz_nos:
                unique_tasks.append(task)
                seen_quiz_nos.add(task.quiz_no)
                
        return render_template("quiz_img_review.html", tasks=unique_tasks)

    # 注册蓝图
    from src.services.icandy.routes import image_bp, quiz_bp, distribution_bp, notify_bp
    app.register_blueprint(image_bp)
    app.register_blueprint(quiz_bp)
    app.register_blueprint(distribution_bp)
    app.register_blueprint(notify_bp)

    # 通用 Action 接口（保留兼容）
    # ── 辅助函数 ──────────────────────────────────────
    def _transfer_ref_audio_to_webdav(ref_audio: str) -> str:
        """如果参考音频是 base64，则转储到 WebDAV 并返回路径"""
        import base64
        import io
        import uuid
        from datetime import datetime
        from src.core.webdav_helper import WebDAVClient
        
        if not ref_audio or not (ref_audio.startswith("data:audio/") and ";base64," in ref_audio):
             return ref_audio
             
        try:
            # 解析 base64
            header, encoded = ref_audio.split(",", 1)
            ext = "wav"
            if "/" in header and ";" in header:
                    ext = header.split("/")[1].split(";")[0]
            
            audio_data = base64.b64decode(encoded)
            
            # 构造 WebDAV 路径: tts/refs/YYYY/MM/ref_uuid.ext
            current_month = datetime.now().strftime("%Y/%m")
            filename = f"ref_{uuid.uuid4().hex[:12]}.{ext}"
            base_folder = (getattr(cfg, 'WEBDAV_TTS_BASE_FOLDER', 'tts') or "tts").strip("/")
            ref_path = f"{base_folder}/refs/{current_month}/{filename}"
            
            # 上传到 WebDAV
            dav_client = WebDAVClient(
                base_url=cfg.WEBDAV_URL,
                username=cfg.WEBDAV_USER,
                password=cfg.WEBDAV_PASSWORD,
            )
            dav_client.mkdir(f"{base_folder}/refs/{current_month}", create_parents=True)
            dav_client.upload_fileobj(io.BytesIO(audio_data), ref_path)
            
            logger.info(f"[TTS] 参考音频已成功转储至 WebDAV: {ref_path}")
            return ref_path
        except Exception as e:
            logger.error(f"[TTS] 参考音频转储 WebDAV 失败: {e}")
            return ref_audio # Fallback 到原始数据

    @app.post("/api/action")
    def handle_action():
        from src.services.icandy.routes.quiz import anti_shake_check
        from src.services.icandy.tasks import (
            async_generate_quiz
        )
        
        data = request.get_json(force=True) or {}
        action = data.get("action")
        quiz_infos = data.get("quiz_infos")
        
        # 做一个强壮检测，自动填充 quiz_no ,使用工具snowflake.generate()填充 quiz_no
        if isinstance(quiz_infos, list):
            from src.utils.snow_flake import Snowflake
            snowflake = Snowflake()
            for info in quiz_infos:
                if isinstance(info, dict) and not info.get("quiz_no"):
                    info["quiz_no"] = snowflake.generate()

        # create_ks_distribution_plan 已有独立防抖，跳过通用防抖检查
        if action != "create_ks_distribution_plan":
            if anti_shake_check(action, str(quiz_infos) if quiz_infos else "", duration=10):
                return jsonify(error="短时间内重复请求，请稍后再试"), 429

        if action == "generate_quiz":
            if not quiz_infos:
                return jsonify(error="缺少quiz_infos参数"), 400
            task = async_generate_quiz.delay(quiz_infos)
            return jsonify(status="accepted", task_id=task.id)


        # elif action == "generate_images":
        #     image_prompt_infos = data.get("image_prompt_infos")
        #     if not image_prompt_infos:
        #         return jsonify(error="缺少image_prompt_infos参数"), 400
        #     task = async_generate_images.delay(image_prompt_infos)
        #     return jsonify(status="accepted", task_id=task.id)

        elif action == "tts_generate":
            # Qwen3-TTS 语音合成任务
            text = data.get("text")
            if not text:
                return jsonify(error="缺少text参数"), 400
            
            mode = data.get("mode", "custom")
            voice_name = data.get("voice", "default")
            ref_audio = data.get("ref_audio")
            ref_text = data.get("ref_text")
            instruct = data.get("instruct", "")

            # 自动从音色库查找配置 (如果指定了非默认音色且未上传实时音频)
            if voice_name and voice_name != "default" and not ref_audio:
                from src.services.icandy.extensions import TTSVoice
                # 查找最近一个未删除的同名音色
                stored_voice = TTSVoice.query.filter_by(name=voice_name, is_deleted=False).order_by(TTSVoice.created_at.desc()).first()
                if stored_voice:
                    # 补全参数：优先使用请求中的，请求没有则用库里的
                    if not ref_audio:
                        ref_audio = stored_voice.ref_audio
                    if not ref_text:
                        ref_text = stored_voice.ref_text
                    if not instruct:
                        # 仅在 design 模式下，才将库里的描述作为推理指令 (核心提示词)
                        # clone 模式下，库里的描述通常是备注，不应自动作为推理指令
                        if stored_voice.mode == "design":
                            instruct = stored_voice.instruct
                        else:
                            instruct = ""
                    # 如果请求未指定模式或为默认 custom，且库里有明确模式，则同步库模式
                    if mode == "custom":
                        mode = stored_voice.mode
                    logger.info(f"[TTS] 已从音色库加载配置: name={voice_name}, mode={mode}, has_audio={bool(ref_audio)}")

            # 特殊处理克隆模式下的参考音频：如果是 base64，则保存到 WebDAV 并存路径，避免 DB 字段过长报错
            if mode == "clone" and ref_audio and str(ref_audio).startswith("data:audio/"):
                # 如果 ref_audio 是 base64，转存到 WebDAV（公共逻辑）
                ref_audio = _transfer_ref_audio_to_webdav(ref_audio)

            # 在数据库创建记录
            from src.services.icandy.extensions import TTSTask, db
            tts_record = TTSTask(
                text=text,
                mode=mode,
                instruct=instruct,
                voice=voice_name,
                language=data.get("language", "Chinese"),
                format=data.get("format", "wav"),
                ref_audio=ref_audio,
                ref_text=ref_text,
                author=data.get("author", "anonymous"),
                speed=data.get("speed", 1.0),
                status="pending"
            )
            db.session.add(tts_record)
            db.session.commit()

            payload = {
                "db_task_id": tts_record.id,  # 传递数据库记录 ID
                "text": text,
                "mode": tts_record.mode,
                "voice": tts_record.voice,
                "language": tts_record.language,
                "format": tts_record.format,
                "instruct": tts_record.instruct,
                "ref_audio": tts_record.ref_audio,
                "ref_text": tts_record.ref_text,
                "x_vector_only": data.get("x_vector_only", False),
                "return_timestamps": data.get("return_timestamps", False),
                "sample_rate": data.get("sample_rate", 24000),
                "request_id": data.get("request_id", ""),
                "out_key": data.get("out_key", ""),
            }
            
            from src.services.icandy.extensions import celery_app
            # 使用 send_task 显式名称发送，解耦导入依赖，避免循环引用
            task = celery_app.send_task('icandy_tasks.generate_qwen3_tts', args=[payload])
            
            logger.info(f"[Action] TTS 任务已提交: db_id={tts_record.id}, task_id={task.id}, text_len={len(text)}")
            return jsonify(
                status="accepted",
                task_id=task.id,
                db_id=tts_record.id,
                task="tts_generate",
                provider="qwen3_tts",
                message="task queued"
            )

        elif action == "create_ks_distribution_plan":
            # 调用创建快手分销计划函数（distribution_bp内部已有防抖，此处不重复校验）
            result = create_ks_distribution_plan()
            # 返回函数的响应
            return result

        else:
            return jsonify(error=f"不支持的action: {action}"), 400

    @app.get("/api/tts/voices")
    def list_tts_voices():
        """获取音色库列表"""
        from src.services.icandy.extensions import TTSVoice
        mode = request.args.get("mode")
        query = TTSVoice.query.filter_by(is_deleted=False)
        if mode:
            query = query.filter_by(mode=mode)
        voices = query.order_by(TTSVoice.created_at.desc()).all()
        return jsonify([v.to_dict() for v in voices])

    @app.post("/api/tts/voices")
    def save_tts_voice():
        """保存新的音色到库"""
        from src.services.icandy.extensions import TTSVoice, db
        data = request.get_json(force=True)
        if not data or not data.get("name"):
            return jsonify(error="缺少必要参数 (name)"), 400
        
        mode = data.get("mode", "clone")
        # 克隆模式必须有参考音频，设计模式不需要
        if mode == 'clone' and not data.get("ref_audio"):
            return jsonify(error="克隆模式缺少必要音频文件 (ref_audio)"), 400

        ref_audio = _transfer_ref_audio_to_webdav(data.get("ref_audio"))
        
        voice = TTSVoice(
            name=data["name"],
            mode=data.get("mode", "clone"),
            ref_audio=ref_audio,
            ref_text=data.get("ref_text"),
            instruct=data.get("instruct"),
            remark=data.get("remark"),
            gender=data.get("gender"),
            author=data.get("author", "anonymous")
        )
        db.session.add(voice)
        db.session.commit()
        return jsonify(status="success", id=voice.id)

    @app.put("/api/tts/voices/<voice_id>")
    def update_tts_voice(voice_id):
        """更新音色资料 (重命名/修改指令)"""
        from src.services.icandy.extensions import TTSVoice, db
        voice = TTSVoice.query.get_or_404(voice_id)
        data = request.get_json(force=True)
        
        if "name" in data:
            voice.name = data["name"]
        if "instruct" in data:
            voice.instruct = data["instruct"]
        if "remark" in data:
            voice.remark = data["remark"]
        if "ref_text" in data:
            voice.ref_text = data["ref_text"]
            
        db.session.commit()
        return jsonify(status="success")

    @app.delete("/api/tts/voices/<voice_id>")
    def delete_tts_voice(voice_id):
        """软删除音色"""
        from src.services.icandy.extensions import TTSVoice, db, get_beijing_time
        voice = TTSVoice.query.get_or_404(voice_id)
        voice.is_deleted = True
        voice.deleted_at = get_beijing_time()
        db.session.commit()
        return jsonify(status="success")

    @app.get("/api/tts/history")
    def get_tts_history():
        """获取最近的 TTS 合成记录 (支持分页)"""
        from src.services.icandy.extensions import TTSTask
        page = request.args.get("page", 1, type=int)
        size = request.args.get("size", 20, type=int)
        
        pagination = (
            TTSTask.query
            .filter(TTSTask.is_deleted == False)  # 过滤已删除
            .order_by(TTSTask.created_at.desc())
            .paginate(page=page, per_page=size, error_out=False)
        )
        
        return jsonify({
            "items": [t.to_dict() for t in pagination.items],
            "total": pagination.total,
            "page": pagination.page,
            "pages": pagination.pages,
            "has_next": pagination.has_next,
            "has_prev": pagination.has_prev
        })

    @app.delete("/api/tts/task/<task_id>")
    def delete_tts_task(task_id):
        """软删除 TTS 合成记录"""
        from src.services.icandy.extensions import TTSTask, db, get_beijing_time
        task = TTSTask.query.get_or_404(task_id)
        task.is_deleted = True
        task.deleted_at = get_beijing_time()
        task.deleted_by = request.args.get("operator", "anonymous")
        db.session.commit()
        return jsonify(status="success", message="Record deleted")

    @app.get("/api/tts/status")
    def get_tts_status():
        """获取 TTS 系统状态"""
        from src.services.icandy.tts_client import tts_client
        is_online = tts_client.ping()
        return jsonify({
            "is_online": is_online,
            "status_text": "在线" if is_online else "离线"
        })

    # 任务状态查询
    from celery.result import AsyncResult

    @app.get("/api/task/<task_id>")
    def get_task_status(task_id):
        from src.services.icandy.extensions import celery_app
        task = AsyncResult(task_id, app=celery_app)
        
        # 调试日志：辅助排查状态同步问题
        if task.status != 'PENDING' or int(time.time()) % 10 == 0:
            logger.debug(f"[TaskQuery] id={task_id}, status={task.status}, backend={celery_app.conf.result_backend}")

        response = {"task_id": task_id, "status": task.status, "info": None}
        if task.ready():
            response["info"] = "任务执行成功" if task.successful() else f"任务执行失败：{task.result}"
            if task.successful():
                response["result"] = task.result
        return jsonify(response)

    @app.get("/api/image/tasks/progress")
    def get_image_tasks_progress():
        """查询图片任务进度（支持按 group_id 或 status 过滤）"""
        from src.services.icandy.extensions import ImageTask
        group_id = request.args.get("group_id")
        status = request.args.get("status", "pending")

        q = ImageTask.query.filter(ImageTask.status == status)
        if group_id:
            q = q.filter(ImageTask.group_id == group_id)

        tasks = q.order_by(ImageTask.created_at.desc()).limit(50).all()
        return jsonify([
            {
                "id": t.id,
                "quiz_no": t.quiz_no,
                "quiz_name": t.quiz_name,
                "status": t.status,
                "progress_msg": t.progress_msg,
                "retry_count": t.retry_count,
                "updated_at": t.updated_at.isoformat() if t.updated_at else None,
            } for t in tasks
        ])

    @app.get("/api/quiz/tasks/progress")
    def get_quiz_tasks_progress():
        """查询题目任务进度"""
        from src.services.icandy.extensions import QuizTask
        status = request.args.get("status", "pending")

        q = QuizTask.query.filter(QuizTask.status == status)
        tasks = q.order_by(QuizTask.created_at.desc()).limit(50).all()
        return jsonify([
            {
                "id": t.id,
                "quiz_no": t.quiz_no,
                "title": t.title,
                "status": t.status,
                "progress_msg": t.progress_msg,
                "updated_at": t.updated_at.isoformat() if t.updated_at else None,
            } for t in tasks
        ])


    @app.get("/health")
    def health_check():
        return jsonify(status="healthy"), 200

    @app.get("/ready")
    def readiness_check():
        return jsonify(status="ready"), 200

    # 图片代理
    @app.get("/api/proxy/image/<path:subpath>")
    def proxy_image(subpath):
        """代理获取 WebDAV 图片"""
        base_url = cfg.WEBDAV_URL.rstrip("/")
        clean_subpath = subpath.lstrip("/")

        if base_url.endswith("/dav") and clean_subpath.startswith("dav/"):
            clean_subpath = clean_subpath[4:]

        target_url = f"{base_url}/{clean_subpath}"

        try:
            resp = http_requests.get(
                target_url,
                auth=(cfg.WEBDAV_USER, cfg.WEBDAV_PASSWORD),
                stream=True,
                timeout=10,
            )
            if resp.status_code != 200:
                logger.error(f"从 WebDAV 获取图片失败: {target_url}, 状态码: {resp.status_code}")
                return jsonify(error="图片未找到或从 WebDAV 获取失败"), resp.status_code

            return Response(
                stream_with_context(resp.iter_content(chunk_size=1024)),
                content_type=resp.headers.get("Content-Type", "image/jpeg"),
            )
        except Exception as e:
            logger.exception(f"图片代理错误: {e}")
            return jsonify(error="代理内部错误"), 500



# ── 启动入口 ──────────────────────────────────────
if __name__ == "__main__":
    app = create_app()
    # 从配置读取端口，默认 5001
    port = getattr(cfg, 'FLASK_PORT', 5001)
    app.run(host="0.0.0.0", port=port, debug=True)
