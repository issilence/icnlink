# -*- coding: utf-8 -*-
"""
Qwen3-TTS 客户端封装 - 异步 API 模式

工作流程：
1. POST /api/action 提交任务，获取 task_id
2. GET /api/task/{task_id} 轮询结果
3. 返回音频 URL、时长、timestamps
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional, Tuple, Dict, Any, List

import requests
from src.core.logger import logger
from src.config.config import config as cfg


class Qwen3TTSApiClient:
    """Qwen3-TTS HTTP 客户端 (异步 API 模式)"""
    
    _instance: Optional["Qwen3TTSApiClient"] = None
    
    # 任务状态
    STATUS_PENDING = "PENDING"
    STATUS_PROCESSING = "PROCESSING"
    STATUS_SUCCESS = "SUCCESS"
    STATUS_FAILED = "FAILED"
    
    # 轮询配置
    POLL_INTERVAL = 2.0  # 轮询间隔（秒）
    POLL_TIMEOUT = 300   # 轮询超时（秒）
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        # API 基础 URL
        self.api_base = getattr(cfg, 'TTS_API_BASE', 'http://192.168.123.77:15000')
        self.action_url = f"{self.api_base}/api/action"
        self.task_url_template = f"{self.api_base}/api/task/{{task_id}}"
        
        # 超时配置
        self.timeout = getattr(cfg, 'TTS_API_TIMEOUT', 300)
        
        # 工作目录
        self.work_dir = Path(getattr(cfg, 'QWEN3_TTS_WORK_DIR', 'data/tts_outputs'))
        if not self.work_dir.exists():
            self.work_dir.mkdir(parents=True, exist_ok=True)
    
    def generate(
        self,
        text: str,
        voice: str = "云熙",
        output_format: str = "wav",
        sample_rate: int = 24000,
        output_path: Optional[str] = None,
        instruct: Optional[str] = None,
        mode: str = "custom",
        ref_audio: Optional[str] = None,
        ref_text: Optional[str] = None,
        x_vector_only: bool = False,
        return_timestamps: bool = True,
        speed: float = 1.0
    ) -> Tuple[Optional[str], Dict[str, Any]]:
        """
        向微服务发起合成请求（异步模式）

        Args:
            text: 待合成文本
            voice: 音色标识（如：云熙、云扬等）
            output_format: 输出格式 (wav/mp3)
            sample_rate: 采样率
            output_path: 指定输出路径（可选）
            instruct: 情绪和语调控制提示词
            mode: 生成模式 (custom/clone/design)
            ref_audio: 参考音频 (路径或 Base64)
            ref_text: 参考音频对应的文本
            x_vector_only: 是否仅使用 X-Vector 模式
            return_timestamps: 是否要求返回字级别时间戳
            speed: 播放倍速 (0.5-2.0)，默认1.0

        Returns:
            tuple: (本地文件路径, 元数据字典)
                   元数据包含: duration_sec, timestamps, generate_time_sec 等
        """
        logger.info(
            f"[TTS Client] 发起合成请求: text_len={len(text)} | mode={mode} | "
            f"voice={voice} | timestamps={return_timestamps}"
        )
        
        start_time = time.time()
        
        try:
            # Step 1: 提交任务
            task_id = self._submit_task(
                text=text,
                voice=voice,
                return_timestamps=return_timestamps,
                speed=speed
            )
            
            if not task_id:
                return None, {"error": "提交任务失败"}
            
            logger.info(f"[TTS Client] 任务已提交 | task_id={task_id}")
            
            # Step 2: 轮询获取结果
            result = self._poll_task_result(task_id)
            
            if not result:
                return None, {"error": "轮询任务结果失败"}
            
            # Step 3: 处理结果
            if result.get("status") != self.STATUS_SUCCESS:
                error_msg = result.get("error", "任务执行失败")
                logger.error(f"[TTS Client] 任务失败 | task_id={task_id} | error={error_msg}")
                return None, {"error": error_msg}
            
            # 提取结果数据
            result_data = result.get("result", {})
            audio_url = result_data.get("audio_url", "")
            duration_sec = result_data.get("duration_sec", 0.0)
            timestamps = result_data.get("timestamps", [])
            local_path_server = result_data.get("local_path", "")
            generate_time_sec = result_data.get("generate_time_sec", 0.0)
            webdav_path = result_data.get("webdav_path", "")
            gpu_used = result_data.get("gpu_used", False)
            
            # 下载音频到本地
            if output_path is None:
                timestamp_val = int(start_time * 1000)
                filename = f"tts_{voice}_{timestamp_val}.{output_format}"
                output_path = str(self.work_dir / filename)
            
            # 如果有音频 URL，下载到本地
            if audio_url:
                downloaded = self._download_audio(audio_url, output_path)
                if not downloaded:
                    # 尝试使用服务器本地路径
                    if local_path_server and os.path.exists(local_path_server):
                        import shutil
                        shutil.copy(local_path_server, output_path)
                    else:
                        logger.error(f"[TTS Client] 无法获取音频文件: {audio_url}")
                        return None, {"error": "无法获取音频文件"}
            
            total_time = time.time() - start_time
            
            # 构建元数据
            metadata = {
                "task_id": task_id,
                "text_length": len(text),
                "voice": voice,
                "duration_sec": duration_sec,
                "sample_rate": sample_rate,
                "format": output_format,
                "timestamps": timestamps,
                "generate_time_sec": generate_time_sec,
                "total_time_sec": round(total_time, 2),
                "file_size_bytes": os.path.getsize(output_path) if os.path.exists(output_path) else 0,
                "webdav_path": webdav_path,
                "gpu_used": gpu_used,
                "audio_url": audio_url,
            }
            
            logger.info(
                f"[TTS Client] 合成完成 | 本地路径={output_path} | "
                f"时长={duration_sec:.2f}s | 总耗时={total_time:.2f}s"
            )
            
            return output_path, metadata
            
        except requests.exceptions.Timeout:
            logger.error("[TTS Client] 请求超时")
            return None, {"error": "请求超时"}
        except requests.exceptions.RequestException as e:
            logger.exception(f"[TTS Client] 网络通信失败: {e}")
            return None, {"error": f"网络通信失败: {str(e)}"}
        except Exception as e:
            logger.exception(f"[TTS Client] 发生未捕获异常: {e}")
            return None, {"error": str(e)}
    
    def _submit_task(
        self,
        text: str,
        voice: str = "云熙",
        return_timestamps: bool = True,
        speed: float = 1.0
    ) -> Optional[str]:
        """
        提交 TTS 任务

        Args:
            text: 待合成文本
            voice: 音色标识
            return_timestamps: 是否返回时间戳
            speed: 播放倍速

        Returns:
            task_id 或 None
        """
        payload = {
            "action": "tts_generate",
            "text": text,
            "voice": voice,
            "return_timestamps": return_timestamps,
            "speed": speed
        }
        
        try:
            resp = requests.post(
                self.action_url,
                json=payload,
                timeout=30,
                headers={"Content-Type": "application/json"}
            )
            
            if resp.status_code != 200:
                err_msg = ""
                try:
                    err_msg = resp.json().get("detail", resp.text)
                except Exception:
                    err_msg = resp.text
                logger.error(f"[TTS Client] 提交任务失败, HTTP {resp.status_code}: {err_msg}")
                return None
            
            data = resp.json()
            task_id = data.get("task_id")
            
            if not task_id:
                logger.error(f"[TTS Client] 响应中缺少 task_id: {data}")
                return None
            
            return task_id
            
        except Exception as e:
            logger.error(f"[TTS Client] 提交任务异常: {e}")
            return None
    
    def _poll_task_result(self, task_id: str) -> Optional[Dict[str, Any]]:
        """
        轮询任务结果（指数退避）

        Args:
            task_id: 任务 ID

        Returns:
            任务结果字典或 None
        """
        url = self.task_url_template.format(task_id=task_id)
        start_time = time.time()
        poll_interval = 1.0   # 初始间隔
        max_interval = 5.0    # 最大间隔

        while True:
            elapsed = time.time() - start_time
            if elapsed > self.POLL_TIMEOUT:
                logger.error(f"[TTS Client] 轮询超时 | task_id={task_id} | elapsed={elapsed:.1f}s")
                return None

            try:
                resp = requests.get(url, timeout=10)

                if resp.status_code != 200:
                    logger.warning(
                        f"[TTS Client] 轮询请求失败 | task_id={task_id} | "
                        f"HTTP {resp.status_code}"
                    )
                    time.sleep(poll_interval)
                    poll_interval = min(poll_interval * 1.5, max_interval)
                    continue

                data = resp.json()
                status = data.get("status", "")

                if status == self.STATUS_SUCCESS:
                    logger.info(f"[TTS Client] 任务成功 | task_id={task_id}")
                    return data

                if status == self.STATUS_FAILED:
                    error = data.get("error", "任务失败")
                    logger.error(f"[TTS Client] 任务失败 | task_id={task_id} | error={error}")
                    return data

                # 继续等待
                if status in (self.STATUS_PENDING, self.STATUS_PROCESSING):
                    logger.debug(
                        f"[TTS Client] 任务进行中 | task_id={task_id} | "
                        f"status={status} | elapsed={elapsed:.1f}s"
                    )
                    time.sleep(poll_interval)
                    poll_interval = min(poll_interval * 1.5, max_interval)
                    continue

                # 未知状态
                logger.warning(f"[TTS Client] 未知状态 | task_id={task_id} | status={status}")
                time.sleep(poll_interval)
                poll_interval = min(poll_interval * 1.5, max_interval)

            except requests.exceptions.RequestException as e:
                logger.warning(f"[TTS Client] 轮询请求异常: {e}")
                time.sleep(poll_interval)
                poll_interval = min(poll_interval * 1.5, max_interval)
    
    def _download_audio(self, audio_url: str, output_path: str) -> bool:
        """
        下载音频文件
        
        Args:
            audio_url: 音频 URL（相对路径）
            output_path: 本地输出路径
            
        Returns:
            是否成功
        """
        # 处理相对 URL
        if audio_url.startswith("/"):
            full_url = f"{self.api_base}{audio_url}"
        else:
            full_url = audio_url
        
        try:
            resp = requests.get(full_url, timeout=60, stream=True)
            
            if resp.status_code != 200:
                logger.error(f"[TTS Client] 下载音频失败: HTTP {resp.status_code}")
                return False
            
            with open(output_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
            
            logger.info(f"[TTS Client] 音频下载成功: {output_path}")
            return True
            
        except Exception as e:
            logger.error(f"[TTS Client] 下载音频异常: {e}")
            return False

    def ping(self) -> bool:
        """检查远程微服务是否在线"""
        try:
            health_url = f"{self.api_base}/health"
            resp = requests.get(health_url, timeout=10)
            return resp.status_code == 200
        except Exception:
            return False

    def unload(self):
        """兼容保留方法（微服务模式无需本地卸载）"""
        pass


# 全局客户端实例
tts_client = Qwen3TTSApiClient()
