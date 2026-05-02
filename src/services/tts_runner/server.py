# -*- coding: utf-8 -*-
"""
独立 TTS 微服务 - 基于 FastAPI
仅在收到请求时按需加载模型，并在内存空闲/请求完成后释放显存。
"""
from __future__ import annotations

import os
import time
import tempfile
import asyncio
import json
from pathlib import Path
from typing import Optional, Any

import gc
from fastapi import FastAPI, HTTPException, Request, BackgroundTasks
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from src.core.logger import logger
from src.config.config import config as cfg

# 标记大型库是否可用
import threading

HAS_TORCH = False
try:
    import torch
    import torchaudio
    HAS_TORCH = True
except ImportError:
    pass

app = FastAPI(title="Qwen3 TTS API", description="Standalone TTS API Server for icandy-auto-tools")

# 添加 CORS 支持
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class Qwen3TTSWorker:
    """内部使用的 TTS 模型加载和推理引擎"""
    _instance: Optional["Qwen3TTSWorker"] = None
    _model: Optional[Any] = None
    _loaded_model_id: Optional[str] = None
    _loaded: bool = False
    _last_used: float = 0
    _prompt_cache: dict[str, Any] = {}
    _lock = asyncio.Lock()  # 确保协程间互斥加载和推理
    _cleanup_task: Optional[asyncio.Task] = None  # 延迟清理任务

    # 模型空闲多久后释放显存（秒），0 表示不自动释放
    IDLE_CLEANUP_SECONDS = int(os.getenv("TTS_IDLE_CLEANUP_SECONDS", "120"))

    # 模型变体映射
    MODEL_VARIANTS = {
        "custom": "-CustomVoice",
        "clone": "-Base",
        "design": "-VoiceDesign"
    }

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        # 基础模型 ID (例如 Qwen/Qwen3-TTS-12Hz-1.7B)
        self.base_model_id = getattr(cfg, "QWEN3_TTS_BASE_MODEL_ID", "Qwen/Qwen3-TTS-12Hz-1.7B")
        self.device = getattr(cfg, "QWEN3_TTS_DEVICE", "cuda")
        
        dtype_str = getattr(cfg, "QWEN3_TTS_DTYPE", "bfloat16")
        self.torch_dtype = torch.float16 if dtype_str == "float16" else torch.bfloat16
        self._aligner_model = None

    def _get_aligner(self):
        if self._aligner_model is None:
            logger.info("[TTS Server] 正在懒加载 Qwen3-ForcedAligner-0.6B 到 CPU 以节省显存...")
            try:
                from qwen_asr import Qwen3ForcedAligner
                import torch
                
                # 延长 Hugging Face 读取超时时间，应对镜像站网络波动
                os.environ["HF_HUB_READ_TIMEOUT"] = "120"
                os.environ["HF_HUB_HTTP_TIMEOUT"] = "120"
                
                # 尝试判断本地是否有缓存，如果有则优先使用本地
                model_name = "Qwen/Qwen3-ForcedAligner-0.6B"
                
                # 强制加载到 CPU (0 VRAM)，使用 fp32 确保 CPU 计算兼容性
                self._aligner_model = Qwen3ForcedAligner.from_pretrained(
                    model_name,
                    device_map="cpu",
                    dtype=torch.float32,
                    trust_remote_code=True
                )
                logger.info("[TTS Server] Qwen3-ForcedAligner-0.6B CPU 加载完成")
            except Exception as e:
                if "Read timed out" in str(e):
                    logger.error(f"[TTS Server] 连接镜像站超时，请检查网络或稍后重试: {e}")
                else:
                    logger.error(f"[TTS Server] 加载对齐模型失败: {e}")
                raise e
        return self._aligner_model

    def _get_target_model_id(self, mode: str) -> str:
        """根据模式获取完整的目标模型 ID"""
        suffix = self.MODEL_VARIANTS.get(mode, "-CustomVoice")
        # 如果配置里的 ID 已经包含后缀，先去掉
        clean_base = self.base_model_id
        for s in self.MODEL_VARIANTS.values():
            if clean_base.endswith(s):
                clean_base = clean_base[:-len(s)]
                break
        return f"{clean_base.rstrip('-')}{suffix}"

    async def load_model(self, target_model_id: str) -> bool:
        """异步加载入口"""
        return await asyncio.to_thread(self._load_model_sync, target_model_id)

    def cleanup(self):
        """彻底释放显存控制"""
        logger.info(f"[TTS Server] 释放资源: {self._loaded_model_id}")
        self._model = None
        self._loaded_model_id = None
        self._loaded = False
        self._prompt_cache.clear()
        if HAS_TORCH:
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

    def schedule_cleanup(self):
        """延迟清理：IDLE_CLEANUP_SECONDS 秒后无新请求才释放显存"""
        # 取消之前的延迟清理任务
        if self._cleanup_task and not self._cleanup_task.done():
            self._cleanup_task.cancel()
            logger.info("[TTS Server] 取消之前的延迟清理任务")

        if self.IDLE_CLEANUP_SECONDS <= 0:
            # 不自动释放
            return

        async def _delayed_cleanup():
            try:
                logger.info(f"[TTS Server] {self.IDLE_CLEANUP_SECONDS}s 后无新请求将释放显存")
                await asyncio.sleep(self.IDLE_CLEANUP_SECONDS)
                self.cleanup()
            except asyncio.CancelledError:
                logger.info("[TTS Server] 延迟清理被取消（有新请求）")

        self._cleanup_task = asyncio.create_task(_delayed_cleanup())

    async def generate(self,
                 text: str,
                 mode: str = "custom",
                 voice: str = "default",
                 output_format: str = "wav",
                 sample_rate: int = 24000,
                 instruct: Optional[str] = None,
                 language: str = "Chinese",
                 ref_audio_path: Optional[str] = None,
                 ref_text: Optional[str] = None,
                 x_vector_only: bool = False,
                 return_timestamps: bool = False,
                 speed: float = 1.0) -> tuple[Optional[str], Optional[dict]]:
        """
        统一生成入口，增加异步锁确保单并发
        """
        async with self._lock:
            # 使用 to_thread 避免线程阻塞主事件循环，保持 /health 响应
            return await asyncio.to_thread(
                self._generate_sync,
                text=text,
                mode=mode,
                voice=voice,
                output_format=output_format,
                sample_rate=sample_rate,
                instruct=instruct,
                language=language,
                ref_audio_path=ref_audio_path,
                ref_text=ref_text,
                x_vector_only=x_vector_only,
                return_timestamps=return_timestamps,
                speed=speed
            )

    def _load_model_sync(self, target_model_id: str) -> bool:
        """主加载逻辑 (同步阻塞)"""
        if not HAS_TORCH:
            logger.error("[TTS Server] 环境未安装 torch，无法加载。")
            return False

        if self._loaded and self._model is not None and self._loaded_model_id == target_model_id:
            self._last_used = time.time()
            return True

        if self._loaded:
            logger.info(f"[TTS Server] 切换模型探测: {self._loaded_model_id} -> {target_model_id}")
            # 取消延迟清理任务，避免竞态
            if self._cleanup_task and not self._cleanup_task.done():
                self._cleanup_task.cancel()
            self.cleanup()

        try:
            logger.info(f"[TTS Server] 正在同步加载模型变体: {target_model_id}...")
            start_time = time.time()
            from qwen_tts import Qwen3TTSModel
            
            kwargs = {
                "pretrained_model_name_or_path": target_model_id,
                "device_map": self.device,
                "dtype": self.torch_dtype
            }
            if os.getenv("QWEN3_TTS_FETCH_FLASH_ATTN", "0") == "1" and self.device != "cpu":
                kwargs["attn_implementation"] = "flash_attention_2"
            
            self._model = Qwen3TTSModel.from_pretrained(**kwargs)
            
            # 静默 "Setting pad_token_id to eos_token_id" 警告
            if hasattr(self._model, "generation_config"):
                self._model.generation_config.pad_token_id = self._model.generation_config.eos_token_id
            
            self._loaded_model_id = target_model_id
            self._loaded = True
            self._last_used = time.time()
            
            logger.info(f"[TTS Server] 模型加载成功: {target_model_id} | 耗时={time.time() - start_time:.2f}s")
            return True
        except Exception as e:
            logger.exception(f"[TTS Server] 模型加载失败: {e}")
            self.cleanup()
            return False

    def _generate_sync(self,
                 text: str,
                 mode: str = "custom",
                 voice: str = "default",
                 output_format: str = "wav",
                 sample_rate: int = 24000,
                 instruct: Optional[str] = None,
                 language: str = "Chinese",
                 ref_audio_path: Optional[str] = None,
                 ref_text: Optional[str] = None,
                 x_vector_only: bool = False,
                 return_timestamps: bool = False,
                 speed: float = 1.0) -> tuple[Optional[str], Optional[dict]]:
        """主推理逻辑 (同步阻塞)"""
        target_id = self._get_target_model_id(mode)
        if not self._load_model_sync(target_id):
            return None, {"error": f"模型加载失败: {target_id}"}
        
        # 二次检查：防止 cleanup 竞态导致 _model 被置为 None
        if self._model is None:
            logger.warning("[TTS Server] 模型在加载后被置为 None（cleanup 竞态），重新加载...")
            if not self._load_model_sync(target_id):
                return None, {"error": f"模型重新加载失败: {target_id}"}
        
        timestamps = None

        try:
            start_time = time.time()
            speaker = voice if voice and voice != "default" else "Vivian"
            
            if mode == "clone":
                if not ref_audio_path:
                    return None, {"error": "音色克隆模式必须提供参考音频 (ref_audio)"}
                if not os.path.exists(ref_audio_path):
                    return None, {"error": f"参考音频文件不存在: {ref_audio_path}"}
                
                logger.info(f"[TTS Server] 模式: 音色克隆 | 参考音频: {ref_audio_path} | 参考文本: {ref_text or '未提供'}")
                # 尝试从缓存获取 prompt
                cache_key = f"{ref_audio_path}_{ref_text}"
                if cache_key in self._prompt_cache:
                    prompt = self._prompt_cache[cache_key]
                    logger.info("[TTS Server] 使用缓存的音色 Prompt")
                else:
                    try:
                        # Qwen3-TTS 建议提供 ref_text 以获得更好的克隆效果
                        prompt = self._model.create_voice_clone_prompt(
                            ref_audio=ref_audio_path,
                            ref_text=ref_text
                        )
                        self._prompt_cache[cache_key] = prompt
                    except Exception as ve:
                        error_msg = f"提取音色特征失败: {str(ve)}"
                        logger.error(f"[TTS Server] {error_msg}")
                        return None, {"error": error_msg}
                
                logger.info(f"[TTS Server] 正在调用 generate_voice_clone, return_timestamps={return_timestamps}")
                res = self._model.generate_voice_clone(
                    text=text,
                    language=language,
                    voice_clone_prompt=prompt,
                    x_vector_only_mode=x_vector_only,
                    return_timestamps=return_timestamps
                )
                # 兼容性处理：记录结果类型
                logger.info(f"[TTS Server] 模型返回类型: {type(res)}")
                if isinstance(res, tuple):
                    logger.info(f"[TTS Server] 元组长度: {len(res)}")
                    if len(res) == 3:
                        wavs, sr, timestamps = res
                    else:
                        wavs, sr = res[0], res[1]
                elif isinstance(res, dict):
                    wavs = res.get("wav") or res.get("audio")
                    sr = res.get("sr") or res.get("sample_rate")
                    timestamps = res.get("timestamps")
                else:
                    wavs, sr = res[0], res[1]
                
            elif mode == "design":
                if not instruct:
                    return None, {"error": "文生音色模式必须提供描述指令 (instruct)"}
                
                logger.info(f"[TTS Server] 正在调用 generate_voice_design, return_timestamps={return_timestamps}")
                try:
                    res = self._model.generate_voice_design(
                        text=text,
                        language=language,
                        instruct=instruct,
                        return_timestamps=return_timestamps
                    )
                    if isinstance(res, tuple) and len(res) == 3:
                        wavs, sr, timestamps = res
                    elif isinstance(res, dict):
                        wavs, sr, timestamps = res.get("wav"), res.get("sr"), res.get("timestamps")
                    else:
                        wavs, sr = res[0], res[1]
                except Exception as ve:
                    error_msg = f"文生音色失败: {str(ve)}"
                    logger.error(f"[TTS Server] {error_msg}")
                    return None, {"error": error_msg}
                
            else: # custom mode
                logger.info(f"[TTS Server] 正在调用 generate_custom_voice, return_timestamps={return_timestamps}")
                gen_kwargs = {
                    "text": text,
                    "language": language,
                    "speaker": speaker
                }
                if instruct:
                    gen_kwargs["instruct"] = instruct
                
                try:
                    res = self._model.generate_custom_voice(**gen_kwargs, return_timestamps=return_timestamps)
                    if isinstance(res, tuple) and len(res) == 3:
                        wavs, sr, timestamps = res
                    elif isinstance(res, dict):
                        wavs, sr, timestamps = res.get("wav"), res.get("sr"), res.get("timestamps")
                    else:
                        wavs, sr = res[0], res[1]
                except Exception as ve:
                    error_msg = f"生成失败: {str(ve)}"
                    logger.error(f"[TTS Server] {error_msg}")
                    return None, {"error": error_msg}
            
            # 解析音频来源
            if isinstance(wavs, list):
                wav_array = wavs[0]
            else:
                wav_array = wavs
                
            # 转换到 CPU 上的 torch.Tensor 以便统计和处理
            if isinstance(wav_array, torch.Tensor):
                tensor_wav = wav_array.detach().cpu().to(torch.float32)
            else:
                tensor_wav = torch.from_numpy(wav_array).to(torch.float32).cpu()

            # 强制转换为单声道 (1, N) 形状
            # 防止模型偶尔返回 (N, 1) 被误认为 N 个声道，导致极为刺耳的播放杂音
            tensor_wav = tensor_wav.reshape(1, -1)

            # 统计原始音频信息
            orig_max = tensor_wav.abs().max().item()
            orig_dtype = wav_array.dtype if hasattr(wav_array, 'dtype') else type(wav_array)

            # 归一化处理：防止削波并适当放大
            if orig_max > 0:
                # 限制最大放大增益为 1.5 倍，防止放大底层量化噪声
                gain = min(0.98 / orig_max, 1.5)
                tensor_wav = tensor_wav * gain
                # 防御性处理：将无效数值设为 0
                tensor_wav = torch.nan_to_num(tensor_wav, nan=0.0, posinf=0.0, neginf=0.0)
                logger.info(f"[TTS Server] 音频处理: Max={orig_max:.4f}, Gain={gain:.4f}")
            else:
                logger.warning("[TTS Server] 生成的音频全为 0 (静音)")

            # 我们不再手动转换为 int16，而是保留为 float32 的纯净数值
            # 因为新版本 torchaudio(TorchCodec) 处理手动缩放的 int16 可能存在底层解析 BUG

            # ========== 倍速处理逻辑 ==========
            timestamps_from_model = timestamps is not None  # 标记时间戳来源

            if speed != 1.0:
                logger.info(f"[TTS Server] 应用倍速处理: speed={speed}")
                try:
                    orig_length = tensor_wav.shape[1]
                    # 使用 torchaudio.functional.speed 做变速不变调
                    # 内部通过 resample(int(factor*orig_freq), orig_freq) 实现，GCD 约分后滤波器核远小于手动 resample
                    tensor_wav, _ = torchaudio.functional.speed(
                        waveform=tensor_wav, orig_freq=sr, factor=speed
                    )
                    new_length = tensor_wav.shape[1]
                    logger.info(f"[TTS Server] 倍速处理完成: {orig_length} -> {new_length} samples, ratio={new_length/orig_length:.2f}")
                except Exception as e:
                    logger.error(f"[TTS Server] 倍速处理失败: {e}，使用原始音频")
                    speed = 1.0  # 同步修正，避免 metadata 误导

            # 提取时间戳逻辑 (补充由于模型未返回时间戳导致缺失的情况)
            if return_timestamps and not timestamps:
                logger.info("[TTS Server] TTS模型未返回时间戳，正在使用 ForcedAligner (CPU) 提取...")
                try:
                    import soundfile as sf
                    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp_audio:
                        tmp_path = tmp_audio.name
                    
                    # 使用 soundfile 写入，避免 torchaudio 的编码器 BUG
                    # soundfile 期待的形状是 (frames, channels) 对于多声道，或一维 (frames,) 对于单声道
                    sf.write(tmp_path, tensor_wav.squeeze(0).numpy(), sr)
                    
                    aligner = self._get_aligner()
                    align_lang = language if language != "auto" else "zh"
                    align_results = aligner.align(
                        audio=tmp_path,
                        text=text,
                        language=align_lang
                    )
                    
                    timestamps = []
                    if align_results and len(align_results) > 0:
                        for segment in align_results[0]:
                            timestamps.append({
                                "char": segment.text,
                                "start": round(segment.start_time, 3),
                                "end": round(segment.end_time, 3)
                            })
                    
                    os.remove(tmp_path)
                    logger.info(f"[TTS Server] 时间戳提取完成，共 {len(timestamps)} 个字/词")
                except Exception as e:
                    logger.error(f"[TTS Server] 强制对齐失败: {e}")

            # ========== 倍速后调整时间戳 ==========
            # 仅模型直接返回的时间戳需要调整（对应原始音频时间基准）
            # ForcedAligner 的时间戳已对应变速后音频的实际播放时间，无需再调整
            if speed != 1.0 and timestamps and timestamps_from_model:
                logger.info(f"[TTS Server] 调整模型时间戳以匹配倍速: speed={speed}")
                timestamps = [
                    {
                        "char": ts["char"],
                        "start": round(ts["start"] / speed, 3),
                        "end": round(ts["end"] / speed, 3)
                    }
                    for ts in timestamps
                ]

            # 保存到最终输出文件
            import soundfile as sf
            temp_dir = tempfile.gettempdir()
            timestamp = int(time.time() * 1000)
            output_path = os.path.join(temp_dir, f"tts_{mode}_{timestamp}.{output_format}")
            
            if output_format == "wav":
                sf.write(output_path, tensor_wav.squeeze(0).numpy(), sr)
            else:
                temp_wav = tempfile.mktemp(suffix=".wav")
                sf.write(temp_wav, tensor_wav.squeeze(0).numpy(), sr)
                import subprocess
                cmd = ["ffmpeg", "-y", "-i", temp_wav, "-ar", str(sr), "-ac", "1", "-b:a", "128k", output_path]
                subprocess.run(cmd, check=True, capture_output=True)
                os.remove(temp_wav)
                
            duration_sec = tensor_wav.shape[1] / sr
            generate_time = time.time() - start_time
            logger.info(f"[TTS Server] 音频统计: SR={sr}Hz, Duration={duration_sec:.2f}s, OutputDtype={tensor_wav.dtype}")
            
            metadata = {
                "mode": mode,
                "model_id": target_id,
                "text_length": len(text),
                "voice": speaker,
                "duration_sec": round(duration_sec, 2),
                "generate_time_sec": round(generate_time, 2),
                "speed": speed,
                "timestamps": timestamps
            }
            logger.info(f"[TTS Server] 合成完成 | path={output_path} | duration={duration_sec:.2f}s")
            return output_path, metadata
            
        except Exception as e:
            logger.exception(f"[TTS Server] 合成运行期异常: {e}")
            return None, {"error": str(e)}

worker = Qwen3TTSWorker()

class TTSRequest(BaseModel):
    text: str = Field(..., description="要合成的文本")
    mode: Optional[str] = Field("custom", description="生成模式: custom (精品预设)/clone (音色克隆)/design (文生音色)")
    voice: Optional[str] = Field("default", description="声音标识符 (针对 custom 模式)")
    language: Optional[str] = Field("Chinese", description="语言: Chinese/English/Japanese/Korean")
    format: Optional[str] = Field("wav", description="输出格式: wav/mp3/aac等")
    sample_rate: Optional[int] = Field(24000, description="采样率")
    instruct: Optional[str] = Field(None, description="语音风格或情感控制指令")
    ref_audio: Optional[str] = Field(None, description="参考音频 (路径或 Base64，针对 clone 模式)")
    ref_text: Optional[str] = Field(None, description="参考音频对应的文本 (针对 clone 模式)")
    x_vector_only: Optional[bool] = Field(False, description="是否仅使用 X-Vector 模式")
    return_timestamps: Optional[bool] = Field(False, description="是否返回字级别时间戳")
    speed: Optional[float] = Field(1.0, ge=0.5, le=2.0, description="播放倍速 (0.5-2.0)，默认1.0")

@app.post("/v1/audio/speech")
async def generate_speech(request: TTSRequest, bg_tasks: BackgroundTasks):
    # 处理 ref_audio (如果是 Base64 则存为临时文件)
    ref_path = request.ref_audio
    is_temp_ref = False
    
    if request.ref_audio and request.ref_audio.startswith("data:audio"):
        try:
            import base64
            header, encoded = request.ref_audio.split(",", 1)
            audio_data = base64.b64decode(encoded)
            ext = header.split("/")[1].split(";")[0]
            temp_ref = tempfile.NamedTemporaryFile(delete=False, suffix=f".{ext}")
            temp_ref.write(audio_data)
            temp_ref.close()
            ref_path = temp_ref.name
            is_temp_ref = True
        except Exception as e:
            logger.error(f"[TTS Server] 解析 Base64 参考音频失败: {e}")

    out_path, meta = await worker.generate(
        text=request.text,
        mode=request.mode,
        voice=request.voice,
        language=request.language,
        output_format=request.format,
        sample_rate=request.sample_rate,
        instruct=request.instruct,
        ref_audio_path=ref_path,
        ref_text=request.ref_text,
        x_vector_only=request.x_vector_only,
        return_timestamps=request.return_timestamps,
        speed=request.speed
    )
    
    if is_temp_ref and ref_path and os.path.exists(ref_path):
        os.remove(ref_path)
    
    # 延迟清理显存：IDLE_CLEANUP_SECONDS 秒后无新请求才释放，避免连续请求时模型被反复卸载/加载
    worker.schedule_cleanup()

    if not out_path or "error" in meta:
        raise HTTPException(status_code=500, detail=meta.get("error", "Unknown error"))
        
    def cleanup_file():
        if os.path.exists(out_path):
            os.remove(out_path)
            
    # 文件送出后，将其从服务器删除
    bg_tasks.add_task(cleanup_file)

    if meta.get("timestamps"):
        # 存在海量时间戳时，强制使用 JSON 响应体返回，彻底规避 HTTP Header 长度限制
        import base64
        with open(out_path, "rb") as f:
            audio_b64 = base64.b64encode(f.read()).decode("utf-8")
        
        return JSONResponse(
            content={
                "audio_base64": audio_b64,
                "duration_sec": meta["duration_sec"],
                "generate_time_sec": meta["generate_time_sec"],
                "model_id": meta.get("model_id", ""),
                "timestamps": meta.get("timestamps")
            },
            headers={
                "X-TTS-Duration": str(meta["duration_sec"]),
                "X-TTS-Generate-Time": str(meta["generate_time_sec"]),
                "X-TTS-Model-ID": str(meta.get("model_id", ""))
            }
        )
    else:
        # 普通请求，返回纯二进制文件流
        media_type = "audio/wav" if request.format == "wav" else "audio/mpeg"
        return FileResponse(
            out_path,
            media_type=media_type,
            filename=os.path.basename(out_path),
            headers={
                "X-TTS-Duration": str(meta["duration_sec"]),
                "X-TTS-Generate-Time": str(meta["generate_time_sec"]),
                "X-TTS-Model-ID": str(meta.get("model_id", ""))
            }
        )

@app.get("/health")
def health_check():
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.services.tts_runner.server:app", host="0.0.0.0", port=8000, reload=False)
