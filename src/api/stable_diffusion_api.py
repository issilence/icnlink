import os
import json
import base64
from datetime import datetime
from io import BytesIO

import requests

from typing import Dict, Any, Optional

from src.config.config import config
from src.core.logger import logger
from src.core.webdav_helper import WebDAVClient
from src.core.upload_lsky import LskyProClient


# 自定义异常基类
class SDAPIError(Exception):
    """Stable Diffusion API 自定义异常基类（用于标识业务相关异常）"""
    pass

class SDAPIClient:
    def __init__(self,
                 api_url: str = config.SD_API_URL,
                 sd_model_name: str = config.SD_MODEL_NAME,
                 output_dir: str = config.DOWNLOAD_FOLDER,):
        """
        Stable Diffusion API 客户端
        :param api_url: API接口地址（需以http/https开头）
        :param sd_model_name: 使用的模型名称（不能为空）
        :param output_dir: 输出文件目录
        """
        # 参数有效性校验
        if not api_url.startswith(('http://', 'https://')):
            raise SDAPIError(f"无效的API地址: {api_url}（需以http/https开头）")
        if not sd_model_name.strip():
            raise SDAPIError("模型名称不能为空")

        self.api_url = api_url
        self.sd_model_name = sd_model_name
        self.output_dir = output_dir
        self._validate_output_dir()

    def ping(self) -> bool:
        """检查 API 是否在线"""
        try:
            # 简单的获取配置或根路径检查
            headers = {'Content-Type': 'application/json'}
            # SD WebUI 通常有 /sdapi/v1/options 或 /sdapi/v1/cmd-flags
            # 这里统一去请求一次，看是否通
            url = self.api_url.replace("/sdapi/v1/txt2img", "/sdapi/v1/options")
            response = requests.get(url, timeout=5)
            return response.status_code == 200
        except Exception:
            return False

    def _validate_output_dir(self) -> None:
        """验证输出目录是否存在并创建（细化异常类型）"""
        try:
            os.makedirs(self.output_dir, exist_ok=True)
        except OSError as e:
            raise SDAPIError(f"输出目录创建失败: {str(e)}") from e

    def _submit_post(self, data: Dict[str, Any]) -> requests.Response:
        """
        内部方法：发送POST请求（细化网络异常）
        :param data: 请求数据
        :return: 响应对象
        """
        headers = {'Content-Type': 'application/json'}
        try:
            return requests.post(
                self.api_url,
                data=json.dumps(data),
                headers=headers,
                timeout=90
            )
        except requests.exceptions.RequestException as e:
            raise SDAPIError(f"API请求失败: {str(e)}") from e

    def _clean_filename(self, raw_name: str) -> str:
        """
        清理文件名非法字符（细化输入异常）
        :param raw_name: 原始名称
        :return: 合法文件名（截断前60字符）
        """
        if not raw_name:
            raise SDAPIError("原始文件名不能为空")
        invalid_chars = " /:!=<>|\"*"
        cleaned = "".join([c if c not in invalid_chars else "_" for c in raw_name])
        return cleaned[:60]

    def save_image_to_local(self, b64_image: str, base_name: str) -> tuple[str, str]:
        """
        保存Base64图片（使用统一时间戳，细化IO异常）
        :param b64_image: Base64编码的图片
        :param base_name: 基础文件名
        :return: 完整保存路径
        """
        try:
            # 生成文件名
            filename = f"{self._clean_filename(base_name)}"
            save_path: str = os.path.join(self.output_dir, filename)
            with open(save_path, "wb") as f:
                f.write(base64.b64decode(b64_image))
            return save_path, save_path
        except (IOError, base64.binascii.Error) as e:
            raise SDAPIError(f"图片保存失败: {str(e)}") from e

    def save_image_to_webdav(self, b64_image: str, base_name: str, group_id: str) -> tuple[str, str, int, int]:
        """
        保存Base64图片到WebDAV（使用统一时间戳，细化IO异常）
        :param b64_image: Base64编码的图片
        :param base_name: 基础文件名
        :return: 原图路径、压缩图路径、原图大小(字节)、压缩图大小(字节)
        """
        try:

            # 初始化WebDAV客户端
            dav_client = WebDAVClient(
                base_url=config.WEBDAV_URL,
                username=config.WEBDAV_USER,
                password=config.WEBDAV_PASSWORD,
            )
            # 每月新建一个新的文件夹
            current_month = datetime.now().strftime("%Y/%m")

            # 生成文件名
            filename = f"{self._clean_filename(base_name)}"

            # 将Base64图片解码
            image_data = base64.b64decode(b64_image)
            image_stream = BytesIO(image_data)

            # 判断WEBDAV_BASE_FOLDER是否以/结尾，如果是则去掉/
            if config.WEBDAV_BASE_FOLDER.endswith("/"):
                config.WEBDAV_BASE_FOLDER = config.WEBDAV_BASE_FOLDER[:-1]

            # 拼接WebDAV路径，假设保存到根目录下的images文件夹
            src_base_path = f"{config.WEBDAV_BASE_FOLDER}/{current_month}/{group_id}/original_images"
            # 拼接压缩后的路径
            dst_base_path = f"{config.WEBDAV_BASE_FOLDER}/{current_month}/{group_id}/compressed_images"

            # 确保目录存在
            dav_client.mkdir(f"{src_base_path}")
            dav_client.mkdir(f"{dst_base_path}")

            # 拼接完整路径
            src_path = f"{src_base_path}/{filename}"
            dst_path = f"{dst_base_path}/{filename}"

            # 上传图片到WebDAV
            dav_client.upload_fileobj(image_stream, src_path)

            # 压缩并上传图片
            dav_client.compress_and_upload_image(src_path, dst_path, 100)

            # 获取原图和压缩图的大小
            original_size = dav_client.get_size(src_path)
            compressed_size = dav_client.get_size(dst_path)

            return src_path, dst_path, original_size, compressed_size
        except Exception as e:
            raise SDAPIError(f"图片保存到WebDAV失败: {str(e)}") from e

    def save_image_to_lsky(self, b64_image: str, base_name: str) -> tuple[str, str, int, int]:
        """将 Base64 图片上传到 Lsky Pro 图床"""
        try:
            lsky_client = LskyProClient(
                base_url=config.LSKY_BASE_URL,
                email=config.LSKY_EMAIL,
                password=config.LSKY_PASSWORD,
                strategy_id=int(config.LSKY_STRATEGY_ID) if config.LSKY_STRATEGY_ID else None
            )
            
            # 将Base64图片解码
            image_data = base64.b64decode(b64_image)
            base_name_clean = self._clean_filename(base_name)
            filename = f"{base_name_clean}.png" # 默认 png

            # 1. 在内存中压缩图片
            logger.info("针对 Lsky Pro 正在内存中压缩图片...")
            with BytesIO(image_data) as in_buf:
                from PIL import Image
                with Image.open(in_buf) as img:
                    if img.mode != 'RGB':
                        img = img.convert('RGB')
                    
                    out_buf = BytesIO()
                    img.save(out_buf, format="JPEG", quality=85, optimize=True)
                    compressed_bytes = out_buf.getvalue()

            # 2. 上传原始图片
            logger.info(f"正上传原始图片到 Lsky Pro: {filename}")
            src_url = lsky_client.upload_get_link(image_data, filename)

            # 3. 上传压缩图片
            comp_filename = f"thumb_{filename}"
            logger.info(f"正上传缩略图到 Lsky Pro: {comp_filename}")
            dst_url = lsky_client.upload_get_link(compressed_bytes, comp_filename)

            original_size = len(image_data)
            compressed_size = len(compressed_bytes)

            return src_url, dst_url, original_size, compressed_size
        except Exception as e:
            logger.error(f"图片保存到 Lsky Pro 失败: {e}")
            raise SDAPIError(f"图片保存到 Lsky Pro 失败: {str(e)}") from e

    def save_json_local(self, data: Dict[str, Any], base_name: str, timestamp: str) -> str:
        """
        保存JSON数据（使用统一时间戳，细化数据异常）
        :param data: 要保存的数据
        :param base_name: 基础文件名
        :param timestamp: 统一时间戳
        :return: 完整保存路径
        """
        try:
            # 清理数据
            data_clean = data.copy()
            data_clean.pop('images', None)
            info = data_clean.get('info', {})
            if isinstance(info, str):
                data_clean['info'] = json.loads(info)

            # 输出info文本
            for info_text in data_clean.get('info', {}).get('infotexts', []):
                logger.info (f"{base_name}: {info_text}")

            # 生成文件名（使用统一时间戳）
            filename = f"{self._clean_filename(base_name)}_{timestamp}.json"
            save_path = os.path.join(self.output_dir, filename)

            with open(save_path, "w", encoding="utf-8") as f:
                json.dump(data_clean, f, indent=4, ensure_ascii=False)
            return save_path
        except (KeyError, json.JSONDecodeError, IOError) as e:
            raise SDAPIError(f"JSON保存失败: {str(e)}") from e

    def generate_image(self,
                       prompt: str,
                       negative_prompt: str = "",
                       filename: Optional[str] = None,
                       image_width=512,
                       image_height=512,
                       save_to_webdav: bool = True,
                       group_id: str = "00000000") -> Dict[str, str]:
        """
        生成图片主方法（支持自定义文件名，全链路异常覆盖）
        :param prompt: 正向提示词
        :param negative_prompt: 反向提示词
        :param image_width: 图片宽度
        :param image_height: 图片高度
        :param filename: 自定义基础文件名（可选）
        :param save_to_webdav: 是否保存到WebDAV（默认True）
        :param group_id: 分组ID（可选）
        :return: 包含图片路径和JSON路径的字典
        """
        # 构造请求数据
        data = {
            'prompt': prompt,
            'negative_prompt': negative_prompt,
            "sd_model_name": self.sd_model_name,
            "width": image_width,
            "height": image_height,
            "steps": 40,
        }

        try:
            # 1. 发送请求并校验状态码
            response = self._submit_post(data)
            response.raise_for_status()  # 非200状态码抛异常

            # 2. 解析响应数据
            try:
                response_data = response.json()
            except json.JSONDecodeError as e:
                raise SDAPIError(f"响应数据非JSON格式: {response.text}") from e

            # 3. 确定基础文件名
            try:
                base_name = self._clean_filename(filename) if filename else self._clean_filename(prompt)
            except SDAPIError:
                raise  # 已通过_clean_filename抛出自定义异常
            except Exception as e:
                raise SDAPIError(f"文件名清理失败: 原始名称={filename or prompt}") from e
            original_size, compressed_size = 0, 0
            # 4. 保存文件
            try:
                if save_to_webdav:
                    if config.LSKY_BASE_URL:
                        logger.info("检测到 Lsky Pro 配置，将优先上传到图床...")
                        image_path, compressed_image_path, original_size, compressed_size = (
                            self.save_image_to_lsky(response_data['images'][0], base_name))
                    else:
                        image_path, compressed_image_path, original_size, compressed_size = (
                            self.save_image_to_webdav(response_data['images'][0], base_name, group_id))
                else:
                    image_path, compressed_image_path = self.save_image_to_local(response_data['images'][0], base_name)
            except SDAPIError:
                raise  # 已通过save_*方法抛出自定义异常

            return {
                "image_path": image_path,
                "compressed_image_path": compressed_image_path,
                "original_size": original_size,
                "compressed_size": compressed_size
            }
        except SDAPIError:
            raise  # 保留自定义异常栈
        except Exception as e:
            raise SDAPIError(f"未知错误: {str(e)}") from e
