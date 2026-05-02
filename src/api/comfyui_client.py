import base64
import copy
import json
import os
import time
from datetime import datetime
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests

from src.config.config import config
from src.core.logger import logger
from src.core.webdav_helper import WebDAVClient
from src.core.upload_lsky import LskyProClient


class ComfyUIAPIError(Exception):
    """ComfyUI API 自定义异常基类（用于标识业务相关异常）"""
    pass


class ComfyUIClient:
    MIMOSA_WORKFLOW = {
        "3": {
            "inputs": {
                "seed": 0,
                "steps": 30,
                "cfg": 8.0,
                "sampler_name": "euler",
                "scheduler": "normal",
                "denoise": 1.0,
                "model": ["4", 0],
                "positive": ["6", 0],
                "negative": ["7", 0],
                "latent_image": ["5", 0]
            },
            "class_type": "KSampler",
            "_meta": {"title": "K采样器"}
        },
        "4": {
            "inputs": {"ckpt_name": config.COMFYUI_MIMOSA_MODEL},
            "class_type": "CheckpointLoaderSimple",
            "_meta": {"title": "Checkpoint加载器（简易）"}
        },
        "5": {
            "inputs": {"width": 512, "height": 512, "batch_size": 1},
            "class_type": "EmptyLatentImage",
            "_meta": {"title": "空Latent图像"}
        },
        "6": {
            "inputs": {
                "text": "A 1:1 square portrait avatar of a cute young person, expressive face, trendy Gen Z meme aesthetic, surrounded by colorful floating emoji and sticker icons, holding a smartphone with popping chat bubbles, playful and friendly vibe, modern digital illustration, clean vector style, vibrant pastel gradients, smooth shading, centered composition, high detail, crisp lighting, high resolution, social media friendly",
                "clip": ["4", 1]
            },
            "class_type": "CLIPTextEncode",
            "_meta": {"title": "CLIP正向提示词"}
        },
        "7": {
            "inputs": {
                "text": "blurry, low quality, distorted face, extra fingers, extra limbs, malformed anatomy, harsh shadows, cluttered background, text, watermark, logo, signature, nsfw, realistic photo, 3d render",
                "clip": ["4", 1]
            },
            "class_type": "CLIPTextEncode",
            "_meta": {"title": "CLIP反向提示词"}
        },
        "8": {
            "inputs": {"samples": ["3", 0], "vae": ["4", 2]},
            "class_type": "VAEDecode",
            "_meta": {"title": "VAE解码"}
        },
        "9": {
            "inputs": {"filename_prefix": "ComfyUI", "images": ["8", 0]},
            "class_type": "SaveImage",
            "_meta": {"title": "保存图像"}
        }
    }

    def __init__(self,
                 api_url: str = config.COMFYUI_API_URL,
                 output_dir: str = config.DOWNLOAD_FOLDER,
                 timeout: int = config.COMFYUI_REQUEST_TIMEOUT,
                 poll_interval: float = config.COMFYUI_POLL_INTERVAL,
                 max_wait_seconds: int = config.COMFYUI_MAX_WAIT_SECONDS,
                 default_model_name: str = config.COMFYUI_MODEL_NAME,
                 log_prefix: str = ""):
        if not api_url.startswith(("http://", "https://")):
            raise ComfyUIAPIError(f"无效的API地址: {api_url}（需以http/https开头）")
        if timeout <= 0:
            raise ComfyUIAPIError("请求超时时间必须大于0")
        if poll_interval <= 0:
            raise ComfyUIAPIError("轮询间隔必须大于0")
        if max_wait_seconds <= 0:
            raise ComfyUIAPIError("最大等待时间必须大于0")

        self.api_url = api_url.rstrip("/")
        self.output_dir = output_dir
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.max_wait_seconds = max_wait_seconds
        self.default_model_name = default_model_name
        self.log_prefix = log_prefix
        self._validate_output_dir()

    def ping(self) -> bool:
        try:
            response = requests.get(
                f"{self.api_url}/history",
                timeout=min(self.timeout, 5)
            )
            return response.status_code == 200
        except Exception:
            return False

    def _validate_output_dir(self) -> None:
        try:
            os.makedirs(self.output_dir, exist_ok=True)
        except OSError as e:
            raise ComfyUIAPIError(f"输出目录创建失败: {str(e)}") from e

    def _request(self,
                 method: str,
                 endpoint: str,
                 *,
                 params: Optional[Dict[str, Any]] = None,
                 json_data: Optional[Dict[str, Any]] = None,
                 stream: bool = False) -> requests.Response:
        url = f"{self.api_url}{endpoint}"
        try:
            response = requests.request(
                method=method,
                url=url,
                params=params,
                json=json_data,
                timeout=self.timeout,
                stream=stream,
            )
            response.raise_for_status()
            return response
        except requests.exceptions.RequestException as e:
            error_msg = f"API请求失败: {method} {url} - {str(e)}"
            if hasattr(e, 'response') and e.response is not None:
                try:
                    error_msg += f" | Response: {e.response.text}"
                except Exception:
                    pass
            raise ComfyUIAPIError(error_msg) from e

    def _clean_filename(self, raw_name: str) -> str:
        if not raw_name:
            raise ComfyUIAPIError("原始文件名不能为空")
        invalid_chars = " /:!=<>|\"*"
        cleaned = "".join([c if c not in invalid_chars else "_" for c in raw_name])
        return cleaned[:60]

    def _normalize_webdav_base_folder(self) -> str:
        base_folder = config.WEBDAV_BASE_FOLDER or "/dav"
        return base_folder[:-1] if base_folder.endswith("/") else base_folder

    def _build_view_url(self, filename: str, subfolder: str = "", folder_type: str = "output") -> str:
        params = [
            f"filename={quote(filename)}",
            f"type={quote(folder_type)}",
        ]
        if subfolder:
            params.append(f"subfolder={quote(subfolder)}")
        return f"{self.api_url}/view?{'&'.join(params)}"

    def _fetch_image_bytes(self, filename: str, subfolder: str = "", folder_type: str = "output") -> bytes:
        params = {
            "filename": filename,
            "type": folder_type,
        }
        if subfolder:
            params["subfolder"] = subfolder

        response = self._request("GET", "/view", params=params, stream=True)
        try:
            return response.content
        except Exception as e:
            raise ComfyUIAPIError(f"读取图片数据失败: {filename} - {str(e)}") from e

    def update_workflow(self,
                        workflow: Dict[str, Any],
                        updates: Dict[str, Any],
                        by: str = "title") -> Dict[str, Any]:
        """更新工作流中指定节点的输入参数
        
        Args:
            workflow: 工作流字典
            updates: 更新内容, 格式为 {节点标识: {输入字段: 值}}
            by: 查找节点的依据, 'title' (根据 _meta.title) 或 'class' (根据 class_type) 或 'id' (直接根据 key)
        """
        if not isinstance(workflow, dict) or not workflow:
            raise ComfyUIAPIError("workflow 不能为空")
            
        workflow_copy = copy.deepcopy(workflow)
        
        for identifier, new_inputs in updates.items():
            found = False
            if by == "id":
                if identifier in workflow_copy:
                    node = workflow_copy[identifier]
                    inputs = node.get("inputs", {})
                    inputs.update(new_inputs)
                    node["inputs"] = inputs
                    found = True
            else:
                for _, node in workflow_copy.items():
                    match = False
                    if by == "title":
                        match = node.get("_meta", {}).get("title") == identifier
                    elif by == "class":
                        match = node.get("class_type") == identifier
                    
                    if match:
                        inputs = node.get("inputs")
                        if not isinstance(inputs, dict):
                            node["inputs"] = {}
                            inputs = node["inputs"]
                        inputs.update(new_inputs)
                        found = True
                    
            if not found:
                logger.warning(f"{self.log_prefix}Workflow update: node not found for {by}={identifier}")
                
        return workflow_copy

    def _inject_model_name(self, workflow: Dict[str, Any], model_name: Optional[str] = None) -> Dict[str, Any]:
        """将选定的模型名称注入到工作流中 (查找 CheckpointLoader 相关的节点)
        """
        target_model_name = (model_name or self.default_model_name or "").strip()
        if not target_model_name:
            return workflow
            
        # 自动补全后缀 (ComfyUI 通常需要完整文件名)
        if not target_model_name.lower().endswith((".safetensors", ".ckpt")):
            target_model_name += ".safetensors"

        updates = {}
        # 寻找 CheckpointLoaderSimple 或类似节点
        for node_id, node_info in workflow.items():
            class_type = node_info.get("class_type", "")
            if "CheckpointLoader" in class_type:
                updates[node_id] = {"ckpt_name": target_model_name}
                
        if updates:
            return self.update_workflow(workflow, updates, by="id")
        return workflow

    def save_image_to_local(self, image_bytes: bytes, base_name: str, ext: str = "png") -> Tuple[str, str]:
        try:
            ext = (ext or "png").lstrip(".")
            filename = f"{self._clean_filename(base_name)}.{ext}"
            save_path = os.path.join(self.output_dir, filename)
            with open(save_path, "wb") as f:
                f.write(image_bytes)
            return save_path, save_path
        except IOError as e:
            raise ComfyUIAPIError(f"图片保存失败: {str(e)}") from e

    def save_image_to_webdav(self,
                             image_bytes: bytes,
                             base_name: str,
                             group_id: str,
                             ext: str = "png") -> Tuple[str, str, int, int]:
        try:
            dav_client = WebDAVClient(
                base_url=config.WEBDAV_URL,
                username=config.WEBDAV_USER,
                password=config.WEBDAV_PASSWORD,
            )
            current_month = datetime.now().strftime("%Y/%m")
            ext = (ext or "png").lstrip(".")
            filename = f"{self._clean_filename(base_name)}.{ext}"

            base_folder = self._normalize_webdav_base_folder()
            # 基础路径优化：先创建公共父目录，减少 mkdir 的递归开销
            group_base_path = f"{base_folder}/{current_month}/{group_id}"
            src_base_path = f"{group_base_path}/original_images"
            dst_base_path = f"{group_base_path}/compressed_images"

            logger.info(f"{self.log_prefix}正在准备 WebDAV 目录: {group_base_path}")
            dav_client.mkdir(src_base_path, create_parents=True)
            dav_client.mkdir(dst_base_path, create_parents=True)

            # 1. 在内存中压缩图片 (不再从 WebDAV 下载回来)
            logger.info(f"{self.log_prefix}正在内存中压缩图片...")
            compressed_buffer = dav_client.compress_image_to_buffer(image_bytes, 100)
            compressed_bytes = compressed_buffer.getvalue()

            src_path = f"{src_base_path}/{filename}"
            dst_path = f"{dst_base_path}/{filename}"

            # 2. 上传原始图片
            logger.info(f"{self.log_prefix}正上传原始图片: {src_path}")
            dav_client.upload_fileobj(BytesIO(image_bytes), src_path)

            # 3. 上传压缩图片
            logger.info(f"{self.log_prefix}正上传压缩图片: {dst_path}")
            dav_client.upload_fileobj(BytesIO(compressed_bytes), dst_path)

            # 直接从内存获取大小，避免额外的网络请求 (dav_client.get_size)
            original_size = len(image_bytes)
            compressed_size = len(compressed_bytes)

            logger.info(f"{self.log_prefix}WebDAV 上传完成: {filename} (原大小: {original_size}, 压缩后: {compressed_size})")
            return src_path, dst_path, original_size, compressed_size
        except Exception as e:
            raise ComfyUIAPIError(f"图片保存到WebDAV失败: {str(e)}") from e

    def save_image_to_lsky(self,
                           image_bytes: bytes,
                           base_name: str,
                           ext: str = "png") -> Tuple[str, str, int, int]:
        """将图片上传到 Lsky Pro 图床
        
        Args:
            image_bytes: 图片原始字节
            base_name: 基础文件名
            ext: 后缀名
            
        Returns:
            Tuple[str, str, int, int]: (原图URL, 缩略图URL, 原图大小, 缩略图大小)
        """
        try:
            lsky_client = LskyProClient(
                base_url=config.LSKY_BASE_URL,
                email=config.LSKY_EMAIL,
                password=config.LSKY_PASSWORD,
                strategy_id=int(config.LSKY_STRATEGY_ID) if config.LSKY_STRATEGY_ID else None
            )
            
            ext = (ext or "png").lstrip(".")
            filename = f"{self._clean_filename(base_name)}.{ext}"
            
            # 1. 在内存中压缩图片 (复用 WebDAVClient 的压缩逻辑或简单实现)
            # 为了减少依赖，这里简单实现一个类似的压缩
            logger.info(f"{self.log_prefix}针对 Lsky Pro 正在内存中压缩图片...")
            from src.core.webdav_helper import WebDAVClient as WDC
            # 临时借用 WDC 的静态/类方法或实例化一个来用，因为里面已经有完善的 PIL 逻辑
            # 注意：实际生产中建议将压缩逻辑提取到更通用的 utils
            with BytesIO(image_bytes) as in_buf:
                from PIL import Image
                with Image.open(in_buf) as img:
                    # 处理透明度
                    if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
                        background = Image.new('RGB', img.size, (255, 255, 255))
                        background.paste(img, mask=img.split()[-1])
                        img = background
                    elif img.mode != 'RGB':
                        img = img.convert('RGB')
                    
                    out_buf = BytesIO()
                    img.save(out_buf, format="JPEG", quality=85, optimize=True)
                    compressed_bytes = out_buf.getvalue()

            # 2. 上传原始图片
            logger.info(f"{self.log_prefix}正上传原始图片到 Lsky Pro: {filename}")
            src_url = lsky_client.upload_get_link(image_bytes, filename)

            # 3. 上传压缩图片
            comp_filename = f"thumb_{filename}"
            logger.info(f"{self.log_prefix}正上传缩略图到 Lsky Pro: {comp_filename}")
            dst_url = lsky_client.upload_get_link(compressed_bytes, comp_filename)

            original_size = len(image_bytes)
            compressed_size = len(compressed_bytes)

            logger.info(f"{self.log_prefix}Lsky Pro 上传完成: {filename} (原URL: {src_url})")
            return src_url, dst_url, original_size, compressed_size
        except Exception as e:
            logger.error(f"{self.log_prefix}图片保存到 Lsky Pro 失败: {e}")
            raise ComfyUIAPIError(f"图片保存到 Lsky Pro 失败: {str(e)}") from e

    def save_json_local(self, data: Dict[str, Any], base_name: str, timestamp: str) -> str:
        try:
            filename = f"{self._clean_filename(base_name)}_{timestamp}.json"
            save_path = os.path.join(self.output_dir, filename)
            with open(save_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4, ensure_ascii=False)
            return save_path
        except IOError as e:
            raise ComfyUIAPIError(f"JSON保存失败: {str(e)}") from e

    def submit_prompt(self,
                      workflow: Dict[str, Any],
                      client_id: Optional[str] = None,
                      extra_data: Optional[Dict[str, Any]] = None,
                      model_name: Optional[str] = None) -> str:
        workflow_to_submit = self._inject_model_name(workflow, model_name=model_name)

        payload: Dict[str, Any] = {"prompt": workflow_to_submit}
        if client_id:
            payload["client_id"] = client_id
        if extra_data:
            payload["extra_data"] = extra_data

        response = self._request("POST", "/prompt", json_data=payload)
        try:
            response_data = response.json()
        except json.JSONDecodeError as e:
            raise ComfyUIAPIError(f"/prompt 响应数据非JSON格式: {response.text}") from e

        prompt_id = response_data.get("prompt_id")
        if not prompt_id:
            raise ComfyUIAPIError(f"/prompt 未返回 prompt_id: {response_data}")

        logger.info(f"{self.log_prefix}ComfyUI prompt submitted, prompt_id={prompt_id}")
        return prompt_id

    def get_history(self, prompt_id: str) -> Dict[str, Any]:
        if not prompt_id:
            raise ComfyUIAPIError("prompt_id 不能为空")

        response = self._request("GET", f"/history/{prompt_id}")
        try:
            response_data = response.json()
        except json.JSONDecodeError as e:
            raise ComfyUIAPIError(f"/history 响应数据非JSON格式: {response.text}") from e

        if not isinstance(response_data, dict):
            raise ComfyUIAPIError(f"/history 响应格式异常: {response_data}")
        return response_data

    def wait_for_completion(self, prompt_id: str) -> Dict[str, Any]:
        deadline = time.time() + self.max_wait_seconds

        while time.time() < deadline:
            history_data = self.get_history(prompt_id)
            prompt_history = history_data.get(prompt_id)

            if prompt_history:
                status = prompt_history.get("status", {})
                completed = status.get("completed", False)
                status_str = status.get("status_str", "")

                if completed:
                    logger.info(f"{self.log_prefix}ComfyUI prompt completed, prompt_id={prompt_id}")
                    return prompt_history

                if status_str in {"error", "failed"}:
                    messages = prompt_history.get("messages", [])
                    raise ComfyUIAPIError(
                        f"ComfyUI任务执行失败: prompt_id={prompt_id}, status={status_str}, messages={messages}"
                    )

            time.sleep(self.poll_interval)

        raise ComfyUIAPIError(
            f"ComfyUI任务执行超时: prompt_id={prompt_id}, max_wait_seconds={self.max_wait_seconds}"
        )

    def extract_output_images(self, prompt_history: Dict[str, Any]) -> List[Dict[str, Any]]:
        outputs = prompt_history.get("outputs", {})
        if not isinstance(outputs, dict):
            raise ComfyUIAPIError(f"history outputs 格式异常: {outputs}")

        images: List[Dict[str, Any]] = []
        for node_id, node_output in outputs.items():
            node_images = node_output.get("images", [])
            if not isinstance(node_images, list):
                continue
            for image in node_images:
                if not isinstance(image, dict):
                    continue
                filename = image.get("filename")
                if not filename:
                    continue
                images.append({
                    "node_id": node_id,
                    "filename": filename,
                    "subfolder": image.get("subfolder", ""),
                    "type": image.get("type", "output"),
                })

        if not images:
            raise ComfyUIAPIError(f"未从 history 中提取到图片输出: {prompt_history}")

        return images

    def generate_image(self,
                       workflow: Dict[str, Any],
                       filename: Optional[str] = None,
                       save_to_webdav: bool = True,
                       group_id: str = "00000000",
                       client_id: Optional[str] = None,
                       extra_data: Optional[Dict[str, Any]] = None,
                       image_index: int = 0,
                       save_history_json: bool = False,
                       model_name: Optional[str] = None,
                       **kwargs) -> Dict[str, Any]:
        """生成图像的核心方法
        """
        # 兼容性处理: 支持 image_filename 别名
        final_filename = filename or kwargs.get("image_filename") or kwargs.get("filename")
        
        try:
            prompt_id = self.submit_prompt(
                workflow,
                client_id=client_id,
                extra_data=extra_data,
                model_name=model_name,
            )
            prompt_history = self.wait_for_completion(prompt_id)
            output_images = self.extract_output_images(prompt_history)

            if image_index < 0 or image_index >= len(output_images):
                raise ComfyUIAPIError(
                    f"image_index 越界: {image_index}，当前可用图片数量={len(output_images)}"
                )

            target_image = output_images[image_index]
            image_bytes = self._fetch_image_bytes(
                filename=target_image["filename"],
                subfolder=target_image["subfolder"],
                folder_type=target_image["type"],
            )

            if final_filename:
                # 剥离文件名中的现有后缀，防止后续 save_image_to_webdav/local 重复添加
                base_name_raw = os.path.splitext(final_filename)[0]
                base_name = self._clean_filename(base_name_raw)
            else:
                base_name = self._clean_filename(prompt_id)

            ext = os.path.splitext(target_image["filename"])[1].lstrip(".") or "png"

            original_size, compressed_size = 0, 0
            image_path, compressed_image_path = "", ""

            if save_to_webdav:
                if config.LSKY_BASE_URL:
                    logger.info(f"{self.log_prefix}检测到 Lsky Pro 配置，将优先上传到图床...")
                    image_path, compressed_image_path, original_size, compressed_size = self.save_image_to_lsky(
                        image_bytes=image_bytes,
                        base_name=base_name,
                        ext=ext,
                    )
                else:
                    image_path, compressed_image_path, original_size, compressed_size = self.save_image_to_webdav(
                        image_bytes=image_bytes,
                        base_name=base_name,
                        group_id=group_id,
                        ext=ext,
                    )
            else:
                image_path, compressed_image_path = self.save_image_to_local(
                    image_bytes=image_bytes,
                    base_name=base_name,
                    ext=ext,
                )

            return {
                "prompt_id": prompt_id,
                "src_path": image_path,
                "dst_path": compressed_image_path,
                "image_path": image_path,  # 保持兼容性
                "compressed_image_path": compressed_image_path,  # 保持兼容性
                "original_size": original_size,
                "compressed_size": compressed_size,
                "history_json_path": "",
                "view_filename": target_image["filename"],
                "view_subfolder": target_image["subfolder"],
                "view_type": target_image["type"],
                "output_images": output_images,
                "model_name": model_name or self.default_model_name,
            }
        except ComfyUIAPIError:
            raise
        except Exception as e:
            raise ComfyUIAPIError(f"生成图片过程中发生错误: {str(e)}") from e

    def generate_mimosa_image(self,
                              prompt: Optional[str] = None,
                              negative_prompt: Optional[str] = None,
                              seed: Optional[int] = None,
                              **kwargs) -> Dict[str, Any]:
        """使用「含羞草」工作流生成图像
        
        Args:
            prompt: 正向提示词
            negative_prompt: 反向提示词
            seed: 种子
            **kwargs: 其他参数 (如 filename, width, height, group_id 等)
        """
        workflow = copy.deepcopy(self.MIMOSA_WORKFLOW)
        updates = {}
        
        if prompt:
            updates["CLIP正向提示词"] = {"text": prompt}
        if negative_prompt:
            updates["CLIP反向提示词"] = {"text": negative_prompt}
        if seed is not None:
            updates["K采样器"] = {"seed": seed}
        else:
            updates["K采样器"] = {"seed": int(time.time() * 1000) % 0xffffffffffffffff}
            
        if updates:
            workflow = self.update_workflow(workflow, updates, by="title")
            
        return self.generate_image(workflow, **kwargs)

    def generate_standard_image(self,
                                prompt: str,
                                negative_prompt: str = "blurry, low quality",
                                width: int = 512,
                                height: int = 512,
                                seed: Optional[int] = None,
                                filename: Optional[str] = None,
                                **kwargs) -> Dict[str, Any]:
        """通用的文生图方法 (基于基础五节点格式)
        
        Args:
            prompt: 正向提示词
            negative_prompt: 反向提示词
            width: 宽度
            height: 高度
            seed: 种子
            filename: 文件名
            **kwargs: 其他参数
        """
        # 兼容旧参数名 image_width/image_height 等
        final_width = width or kwargs.get("image_width", 512)
        final_height = height or kwargs.get("image_height", 512)
        final_filename = filename or kwargs.get("image_filename")

        workflow = copy.deepcopy(self.MIMOSA_WORKFLOW)
        updates = {
            "CLIP正向提示词": {"text": prompt},
            "CLIP反向提示词": {"text": negative_prompt},
            "空Latent图像": {"width": final_width, "height": final_height},
        }
        if seed is not None:
            updates["K采样器"] = {"seed": seed}
        else:
            updates["K采样器"] = {"seed": int(time.time() * 1000) % 0xffffffffffffffff}
            
        workflow = self.update_workflow(workflow, updates, by="title")
        return self.generate_image(workflow, filename=final_filename, **kwargs)


if __name__ == '__main__':
    # 简单的冒烟测试
    client = ComfyUIClient()
    print(client.generate_standard_image(prompt="一个包含人和动物的图片"))