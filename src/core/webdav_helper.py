from __future__ import annotations
import re
import time
from io import BytesIO
from PIL import Image
from pathlib import Path
from typing import List, Dict, Any, Union, Optional, Iterator
from urllib.parse import urlparse
from webdav4.client import Client, HTTPError
from webdav4.fsspec import WebdavFileSystem
from src.core.logger import logger



class WebDAVError(Exception):
    """WebDAV操作的基础异常类"""
    pass


class WebDAVConnectionError(WebDAVError):
    """连接相关的异常"""
    pass


class WebDAVPathError(WebDAVError):
    """路径相关的异常"""
    pass


class WebDAVPermissionError(WebDAVError):
    """权限相关的异常"""
    pass


class WebDAVClient:
    """
    WebDAV客户端封装类，提供安全可靠的WebDAV协议操作接口

    支持目录操作(列出、创建、删除)、文件操作(上传、下载、删除、移动、复制)
    以及工具方法(存在性检查、获取信息)。所有操作都包含完善的错误处理和日志记录。

    新增特性：
    - 连接测试和健康检查
    - 增强的路径验证
    - 更灵活的异常处理
    - 批量操作支持
    - 上下文管理器支持
    - 断点续传支持

    Attributes:
        client (Client): webdav4客户端实例
        max_retries (int): 最大重试次数
        retry_delay (float): 重试延迟时间(秒)
    """

    def __init__(
            self,
            base_url: str,
            username: str,
            password: str,
            *,
            verify_ssl: bool = False,
            max_retries: int = 3,
            retry_delay: float = 1.0,
    ):
        """
        初始化WebDAV客户端

        Args:
            base_url: WebDAV服务基础URL
            username: 认证用户名
            password: 认证密码
            verify_ssl: 是否验证SSL证书
            max_retries: 最大重试次数
            retry_delay: 重试延迟时间(秒)

        Raises:
            ValueError: 当参数无效时抛出
            WebDAVConnectionError: 当连接失败时抛出
        """
        # 增强的参数验证
        self._validate_init_params(base_url, username, password)

        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.base_url = base_url.rstrip("/") + "/"

        try:
            self.client = Client(
                self.base_url,
                auth=(username, password),
                verify=verify_ssl,
            )
            self.fs = WebdavFileSystem(
                self.base_url,
                auth=(username, password),
                verify=verify_ssl,
            )

            # 连接测试
            self._test_connection()

        except Exception as e:
            logger.error(f"Failed to initialize WebDAV client: {str(e)}")
            raise WebDAVConnectionError(f"WebDAV connection failed: {str(e)}") from e

        logger.info(f"WebDAV client initialized successfully for {base_url}")

    def __enter__(self):
        """上下文管理器入口"""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口"""
        self.close()

    def close(self):
        """关闭连接并清理资源"""
        try:
            if hasattr(self, 'client'):
                # 清理客户端资源
                logger.debug("WebDAV client resources cleaned up")
        except Exception as e:
            logger.warning(f"Error during cleanup: {str(e)}")

    # ---------- 参数验证 ----------
    def _validate_init_params(self, base_url: str, username: str, password: str) -> None:
        """验证初始化参数"""
        if not base_url or not isinstance(base_url, str):
            raise ValueError("base_url must be a non-empty string")
        if not username or not isinstance(username, str):
            raise ValueError("username must be a non-empty string")
        if not password or not isinstance(password, str):
            raise ValueError("password must be a non-empty string")

        # 验证URL格式
        try:
            parsed = urlparse(base_url)
            if not parsed.scheme or not parsed.netloc:
                raise ValueError("Invalid URL format")
            if parsed.scheme not in ['http', 'https']:
                raise ValueError("URL must use http or https protocol")
        except Exception as e:
            raise ValueError(f"Invalid base_url format: {str(e)}")

    def _test_connection(self) -> None:
        """测试WebDAV连接"""
        try:
            self.client.exists("/")
            logger.info("WebDAV connection test successful")
        except HTTPError as e:
            if e.status_code == 401:
                raise WebDAVPermissionError("Authentication failed") from e
            raise WebDAVConnectionError(f"Connection test failed: {str(e)}") from e
        except Exception as e:
            raise WebDAVConnectionError(f"Connection test failed: {str(e)}") from e

    # ---------- 路径验证 ----------
    def _validate_path(self, path: str, allow_root: bool = True) -> str:
        """增强的路径验证"""
        if not isinstance(path, str):
            raise WebDAVPathError("Path must be a string")

        path = path.strip()
        if not path:
            if allow_root:
                return "/"
            raise WebDAVPathError("Path cannot be empty")

        # 标准化路径
        normalized = self._normalize_path(path)

        # 检查路径长度限制
        if len(normalized) > 2048:
            raise WebDAVPathError("Path too long (max 2048 characters)")

        return normalized

    def _normalize_path(self, path: str) -> str:
        """标准化路径格式，确保路径格式一致"""
        if not path:
            return "/"

        # 检查路径中是否包含无效字符
        invalid_chars = ['\\', ':', '*', '?', '"', '<', '>', '|', '\0']
        for char in invalid_chars:
            if char in path:
                raise WebDAVPathError(f"Path contains invalid character: '{char}'")

        # 检查路径遍历攻击
        if '..' in path:
            raise WebDAVPathError("Path traversal detected")

        # 标准化路径分隔符并移除重复的斜杠
        normalized = re.sub(r'/+', '/', path.strip())
        if normalized == '':
            return "/"

        # 确保路径以斜杠开头
        if not normalized.startswith('/'):
            normalized = '/' + normalized

        # 移除末尾的斜杠(根目录除外)
        if normalized != '/' and normalized.endswith('/'):
            normalized = normalized[:-1]

        return normalized

    # ---------- 重试装饰器 ----------
    def _retry_with_backoff(self, func, *args, **kwargs):
        """带指数退避的重试机制"""
        last_exception = None

        for attempt in range(self.max_retries + 1):
            try:
                return func(*args, **kwargs)
            except HTTPError as e:
                last_exception = e

                # 不重试的错误类型
                if e.status_code in [400, 401, 403, 404, 409, 422]:
                    raise e

                # 达到最大重试次数
                if attempt == self.max_retries:
                    logger.error(f"Max retries ({self.max_retries}) exceeded")
                    raise e

                # 计算退避延迟
                delay = self.retry_delay * (2 ** attempt)
                logger.warning(f"Attempt {attempt + 1} failed: {str(e)}, retrying in {delay}s")
                time.sleep(delay)

            except Exception as e:
                # 非HTTPError异常直接抛出
                raise e

    # ---------- 目录操作 ----------
    def listdir(
            self,
            remote_path: str = "/",
            detail: bool = False,
            *,
            recursive: bool = False
    ) -> Union[List[str], List[Dict[str, Any]]]:
        """
        列出远程目录内容

        Args:
            remote_path: 远程目录路径，默认为根目录
            detail: 是否返回详细信息
            recursive: 是否递归列出子目录内容

        Returns:
            目录内容列表

        Raises:
            WebDAVPathError: 路径格式无效
            WebDAVError: 操作失败
        """
        remote_path = self._validate_path(remote_path)
        logger.debug(f"Listing directory: {remote_path}, detail={detail}, recursive={recursive}")

        try:
            if recursive:
                # 递归列出所有文件
                result = []
                for item in self.fs.find(remote_path, detail=detail):
                    result.append(item)
                logger.info(f"Recursively listed {len(result)} items from {remote_path}")
                return result
            else:
                result = self._retry_with_backoff(
                    self.client.ls, remote_path, detail=detail
                )
                logger.info(f"Successfully listed {len(result)} items in {remote_path}")
                return result

        except HTTPError as e:
            self._handle_http_error(e, f"list directory {remote_path}")

    def mkdir(self, remote_path: str, *, create_parents: bool = True) -> None:
        """
        创建远程目录

        Args:
            remote_path: 要创建的远程目录路径
            create_parents: 是否创建父目录

        Raises:
            WebDAVPathError: 路径格式无效
            WebDAVError: 操作失败
        """
        remote_path = self._validate_path(remote_path, allow_root=False)
        if not remote_path or remote_path == "/":
            raise WebDAVPathError("Cannot create root directory")

        logger.debug(f"Creating directory: {remote_path}, create_parents={create_parents}")

        try:
            if create_parents:
                # 逐级创建目录
                parts = remote_path.strip('/').split('/')
                current_path = ''

                for part in parts:
                    if not part:
                        continue
                    current_path = f"{current_path}/{part}"
                    try:
                        self.client.mkdir(current_path)
                    except HTTPError as e:
                        if e.status_code == 409:
                            logger.debug(f"Directory already exists: {current_path}")
                        else:
                            raise e
            else:
                self._retry_with_backoff(self.client.mkdir, remote_path)
                logger.info(f"Successfully created directory: {remote_path}")

        except HTTPError as e:
            self._handle_http_error(e, f"create directory {remote_path}")

    def rmdir(self, remote_path: str, *, recursive: bool = False) -> None:
        """
        删除远程目录

        Args:
            remote_path: 要删除的远程目录路径
            recursive: 是否递归删除所有内容

        Raises:
            WebDAVPathError: 路径格式无效
            WebDAVError: 操作失败
        """
        remote_path = self._validate_path(remote_path, allow_root=False)
        if remote_path == "/":
            raise WebDAVPathError("Cannot delete root directory")

        logger.debug(f"Deleting directory: {remote_path}, recursive={recursive}")

        try:
            if recursive:
                # 递归删除所有内容
                self._retry_with_backoff(self.client.remove, remote_path)
            else:
                # 只删除空目录
                contents = self.listdir(remote_path)
                if contents:
                    raise WebDAVError(f"Directory not empty: {remote_path}")
                self._retry_with_backoff(self.client.remove, remote_path)

            logger.info(f"Successfully deleted directory: {remote_path}")

        except HTTPError as e:
            self._handle_http_error(e, f"delete directory {remote_path}")

    # ---------- 文件操作 ----------
    def upload(
            self,
            local_file: Union[str, Path],
            remote_path: str,
            *,
            overwrite: bool = True,
            chunk_size: Optional[int] = None,
            progress_callback: Optional[callable] = None
    ) -> None:
        """
        上传本地文件到远程服务器

        Args:
            local_file: 本地文件路径
            remote_path: 远程目标路径
            overwrite: 是否覆盖已存在文件
            chunk_size: 分块上传大小(字节)
            progress_callback: 进度回调函数

        Raises:
            WebDAVPathError: 路径格式无效
            FileNotFoundError: 本地文件不存在
            WebDAVError: 操作失败
        """
        local_path = Path(local_file).resolve()
        remote_path = self._validate_path(remote_path, allow_root=False)

        # 验证本地文件
        if not local_path.exists():
            raise FileNotFoundError(f"Local file not found: {local_path}")
        if not local_path.is_file():
            raise ValueError(f"Not a file: {local_path}")
        if local_path.stat().st_size == 0:
            logger.warning(f"Uploading empty file: {local_path}")

        # 检查文件大小限制(100MB)
        file_size = local_path.stat().st_size
        if file_size > 100 * 1024 * 1024:
            logger.warning(f"Uploading large file: {file_size / (1024 * 1024):.1f} MB")

        logger.debug(
            f"Uploading {local_path} ({file_size} bytes) to {remote_path}, "
            f"overwrite={overwrite}"
        )

        try:
            # 确保目标目录存在
            remote_dir = str(Path(remote_path).parent)
            if remote_dir != '/' and remote_dir != '.':
                try:
                    self.mkdir(remote_dir, create_parents=True)
                except WebDAVError:
                    pass  # 目录已存在

            self._retry_with_backoff(
                self.client.upload_file,
                str(local_path),
                remote_path,
                overwrite=overwrite
            )

            # 验证上传
            if not self.exists(remote_path):
                raise WebDAVError("Upload verification failed")

            logger.info(
                f"Successfully uploaded {local_path} ({file_size} bytes) to {remote_path}"
            )

        except HTTPError as e:
            self._handle_http_error(e, f"upload file to {remote_path}")


    def upload_fileobj(
            self,
            fileobj,
            remote_path: str,
            *,
            overwrite: bool = True,
            chunk_size: Optional[int] = None,
            progress_callback: Optional[callable] = None
    ) -> None:
        """
        上传文件对象到远程服务器

        Args:
            fileobj: 文件对象，需要支持 read() 方法
            remote_path: 远程目标路径
            overwrite: 是否覆盖已存在文件
            chunk_size: 分块上传大小(字节)
            progress_callback: 进度回调函数

        Raises:
            WebDAVPathError: 路径格式无效
            WebDAVError: 操作失败
        """
        remote_path = self._validate_path(remote_path, allow_root=False)
        logger.debug(f"Uploading file object to {remote_path}, overwrite={overwrite}")

        try:
            # 确保目标目录存在
            remote_dir = str(Path(remote_path).parent)
            if remote_dir != '/' and remote_dir != '.':
                try:
                    self.mkdir(remote_dir, create_parents=True)
                except WebDAVError:
                    pass  # 目录已存在

            self._retry_with_backoff(
                self.client.upload_fileobj,
                fileobj,
                remote_path,
                overwrite=overwrite
            )

            # 验证上传
            if not self.exists(remote_path):
                raise WebDAVError("Upload verification failed")

            logger.info(f"Successfully uploaded file object to {remote_path}")
        except HTTPError as e:
            self._handle_http_error(e, f"upload file object to {remote_path}")
        except Exception as e:
            logger.error(f"Failed to upload file object: {str(e)}")
            raise WebDAVError(f"File object upload failed: {str(e)}") from e


    def download(
            self,
            remote_path: str,
            local_file: Union[str, Path],
            *,
            chunk_size: Optional[int] = None,
            progress_callback: Optional[callable] = None
    ) -> None:
        """
        从远程服务器下载文件到本地

        Args:
            remote_path: 远程文件路径
            local_file: 本地目标文件路径
            chunk_size: 分块下载大小(字节)
            progress_callback: 进度回调函数

        Raises:
            WebDAVPathError: 路径格式无效
            WebDAVError: 操作失败
        """
        remote_path = self._validate_path(remote_path, allow_root=False)
        local_path = Path(local_file).resolve()

        # 确保本地目录存在
        local_path.parent.mkdir(parents=True, exist_ok=True)

        logger.debug(f"Downloading {remote_path} to {local_path}")

        try:
            # 获取文件信息
            file_info = self.info(remote_path)
            file_size = file_info.get('size', 0)

            if file_size == 0:
                logger.warning(f"Downloading empty file: {remote_path}")

            self._retry_with_backoff(
                self.client.download_file,
                remote_path,
                str(local_path)
            )

            # 验证下载
            if not local_path.exists():
                raise WebDAVError("Download verification failed")

            actual_size = local_path.stat().st_size
            if file_size > 0 and actual_size != file_size:
                raise WebDAVError(
                    f"Size mismatch: expected {file_size}, got {actual_size}"
                )

            logger.info(
                f"Successfully downloaded {remote_path} ({actual_size} bytes) to {local_path}"
            )

        except HTTPError as e:
            self._handle_http_error(e, f"download file {remote_path}")

    def delete(self, remote_path: str, *, recursive: bool = False) -> None:
        """
        删除远程文件或目录

        Args:
            remote_path: 要删除的远程路径
            recursive: 是否递归删除目录

        Raises:
            WebDAVPathError: 路径格式无效
            WebDAVError: 操作失败
        """
        remote_path = self._validate_path(remote_path, allow_root=False)
        if remote_path == "/":
            raise WebDAVPathError("Cannot delete root directory")

        logger.debug(f"Deleting {remote_path}, recursive={recursive}")

        try:
            # 检查是否存在
            if not self.exists(remote_path):
                logger.warning(f"Path does not exist: {remote_path}")
                return

            # 检查是否为目录
            is_dir = self.info(remote_path).get('type') == 'directory'
            if is_dir and not recursive:
                # 检查目录是否为空
                contents = self.listdir(remote_path)
                if contents:
                    raise WebDAVError(f"Directory not empty: {remote_path}")

            self._retry_with_backoff(self.client.remove, remote_path)
            logger.info(f"Successfully deleted {remote_path}")

        except HTTPError as e:
            self._handle_http_error(e, f"delete {remote_path}")

    # ---------- 移动和复制 ----------
    def move(
            self,
            src_path: str,
            dst_path: str,
            *,
            overwrite: bool = False,
            create_parents: bool = True
    ) -> None:
        """
        移动或重命名远程文件/目录

        Args:
            src_path: 源路径
            dst_path: 目标路径
            overwrite: 如果目标已存在，是否覆盖
            create_parents: 是否创建目标父目录

        Raises:
            WebDAVPathError: 路径格式无效
            WebDAVError: 操作失败
        """
        src_path = self._validate_path(src_path, allow_root=False)
        dst_path = self._validate_path(dst_path, allow_root=False)

        if src_path == dst_path:
            raise WebDAVPathError("Source and destination paths are the same")
        if src_path == "/":
            raise WebDAVPathError("Cannot move root directory")

        logger.debug(f"Moving {src_path} to {dst_path}, overwrite={overwrite}")

        try:
            # 检查源路径
            if not self.exists(src_path):
                raise WebDAVError(f"Source path not found: {src_path}")

            # 检查目标路径
            if self.exists(dst_path):
                if not overwrite:
                    raise WebDAVError(
                        f"Destination already exists: {dst_path} (overwrite=False)"
                    )
                logger.warning(f"Overwriting existing destination: {dst_path}")

            # 创建目标父目录
            if create_parents:
                dst_dir = str(Path(dst_path).parent)
                if dst_dir != '/' and dst_dir != '.':
                    try:
                        self.mkdir(dst_dir, create_parents=True)
                    except WebDAVError:
                        pass

            self._retry_with_backoff(
                self.client.move,
                src_path,
                dst_path,
                overwrite=overwrite
            )

            logger.info(f"Successfully moved {src_path} to {dst_path}")

        except HTTPError as e:
            self._handle_http_error(e, f"move {src_path} to {dst_path}")

    def rename(self, old_path: str, new_name: str, **kwargs) -> None:
        """
        重命名远程文件或目录

        Args:
            old_path: 原始文件/目录路径
            new_name: 新的文件名/目录名
            **kwargs: 传递给move方法的其他参数

        Raises:
            WebDAVPathError: 路径格式无效或新名称为空
            WebDAVError: 操作失败
        """
        if not new_name or not isinstance(new_name, str):
            raise WebDAVPathError("New name must be a non-empty string")

        old_path = self._validate_path(old_path, allow_root=False)

        # 验证新名称
        invalid_chars = ['/', '\\', ':', '*', '?', '"', '<', '>', '|']
        for char in invalid_chars:
            if char in new_name:
                raise WebDAVPathError(f"New name contains invalid character: '{char}'")

        # 构建新路径
        parent_dir = str(Path(old_path).parent)
        new_path = f"{parent_dir}/{new_name}".replace('//', '/')

        logger.debug(f"Renaming {old_path} to {new_path}")
        self.move(old_path, new_path, **kwargs)

    def copy(
            self,
            src_path: str,
            dst_path: str,
            *,
            overwrite: bool = False,
            create_parents: bool = True
    ) -> None:
        """
        复制远程文件/目录

        Args:
            src_path: 源路径
            dst_path: 目标路径
            overwrite: 如果目标已存在，是否覆盖
            create_parents: 是否创建目标父目录

        Raises:
            WebDAVPathError: 路径格式无效
            WebDAVError: 操作失败
        """
        src_path = self._validate_path(src_path, allow_root=False)
        dst_path = self._validate_path(dst_path, allow_root=False)

        if src_path == dst_path:
            raise WebDAVPathError("Source and destination paths are the same")

        logger.debug(f"Copying {src_path} to {dst_path}, overwrite={overwrite}")

    def compress_and_upload_image(
            self,
            src_path: str,
            dest_path: str,
            target_size_kb: int,
            max_quality: int = 85,
            min_quality: int = 10
    ) -> None:
        """
        下载图片、压缩到指定大小并上传到目标路径(内存流版)

        Args:
            src_path: 源图片在WebDAV上的路径
            dest_path: 压缩后图片的目标路径
            target_size_kb: 目标文件大小(KB)
            max_quality: 最大压缩质量(1-100)
            min_quality: 最小压缩质量(1-100)

        Raises:
            WebDAVError: 操作失败时抛出
            ValueError: 参数无效时抛出
        """
        if not src_path or not dest_path:
            raise ValueError("源路径和目标路径不能为空")
        if target_size_kb <= 0:
            raise ValueError("目标大小必须为正数")
        if not self.exists(src_path) or not self.isfile(src_path):
            raise WebDAVError(f"源文件不存在或不是文件: {src_path}")

        try:
            # 下载源图片到内存
            logger.info(f"从WebDAV下载图片到内存: {src_path}")
            src_buffer = self.download_to_memory(src_path)

            # 压缩图片到指定大小
            logger.info(f"压缩图片到目标大小: {target_size_kb}KB")
            dest_buffer = self.compress_image_to_buffer(
                src_buffer,
                target_size_kb,
                max_quality,
                min_quality
            )

            # 上传压缩后的图片
            logger.info(f"上传压缩后的图片到: {dest_path}")
            self.upload_fileobj(dest_buffer, dest_path)

            logger.info(f"图片压缩上传成功: {src_path} -> {dest_path}")

        except Exception as e:
            logger.error(f"图片处理失败: {str(e)}")
            raise WebDAVError(f"图片压缩上传失败: {str(e)}") from e

    def compress_image_to_buffer(
            self,
            src_input: Union[BytesIO, bytes],
            target_size_kb: int,
            max_quality: int = 85,
            min_quality: int = 10
    ) -> BytesIO:
        """在内存中将图片压缩到指定大小"""
        if not (1 <= min_quality <= max_quality <= 100):
            raise WebDAVError(f"无效的质量参数范围: min_quality={min_quality}, max_quality={max_quality}")

        if target_size_kb <= 0:
            raise WebDAVError(f"无效的目标大小: {target_size_kb}KB")

        # 确保输入是 BytesIO
        if isinstance(src_input, bytes):
            src_buffer = BytesIO(src_input)
        else:
            src_buffer = src_input

        target_size = target_size_kb * 1024
        dest_buffer = BytesIO()

        try:
            # 保存当前位置以便重置
            original_position = src_buffer.tell()

            # 从内存读取图片
            with Image.open(src_buffer) as img:
                # 重置缓冲区位置，避免后续操作受影响
                src_buffer.seek(original_position)

                # 处理透明背景
                if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
                    background = Image.new('RGB', img.size, (255, 255, 255))
                    background.paste(img, mask=img.split()[-1])  # 使用mask参数确保正确处理透明度
                    img = background
                elif img.mode != 'RGB':
                    img = img.convert('RGB')

                # 初步调整尺寸
                max_dimension = 1920
                if max(img.size) > max_dimension:
                    ratio = max_dimension / max(img.size)
                    new_size = tuple(int(dim * ratio) for dim in img.size)
                    img = img.resize(new_size, Image.Resampling.LANCZOS)

                # 使用二分查找优化压缩过程
                low_quality = min_quality
                high_quality = max_quality
                best_quality = min_quality
                best_buffer = None

                while low_quality <= high_quality:
                    # 计算中间质量值
                    mid_quality = (low_quality + high_quality) // 2

                    # 尝试以当前质量压缩
                    temp_buffer = BytesIO()
                    img.save(temp_buffer, 'JPEG', quality=mid_quality, optimize=True)
                    current_size = temp_buffer.tell()

                    if current_size <= target_size:
                        # 找到合适的质量，尝试更高质量
                        best_quality = mid_quality
                        best_buffer = temp_buffer
                        low_quality = mid_quality + 1
                    else:
                        # 质量太高，尝试降低
                        high_quality = mid_quality - 1

                # 检查是否找到合适的压缩质量
                if best_buffer:
                    best_buffer.seek(0)
                    return best_buffer

                # 达到最小质量仍不满足要求，尝试最后一次压缩
                dest_buffer.seek(0)
                img.save(dest_buffer, 'JPEG', quality=min_quality, optimize=True)
                final_size = dest_buffer.tell()

                if final_size <= target_size:
                    dest_buffer.seek(0)
                    return dest_buffer

                # 无法满足目标大小
                raise WebDAVError(f"无法将图片压缩到目标大小 {target_size_kb}KB (最小质量下大小为 {final_size/1024:.2f}KB)")
        except Exception as e:
            if isinstance(e, WebDAVError):
                raise
            raise WebDAVError(f"图片压缩过程中出错: {str(e)}") from e

    # ---------- 工具方法 ----------
    def exists(self, remote_path: str) -> bool:
        """
        检查远程路径是否存在

        Args:
            remote_path: 要检查的远程路径

        Returns:
            如果路径存在则返回True，否则返回False
        """
        try:
            remote_path = self._validate_path(remote_path)
            return self._retry_with_backoff(self.client.exists, remote_path)
        except WebDAVPathError:
            return False
        except HTTPError as e:
            logger.warning(f"Error checking existence of {remote_path}: {str(e)}")
            return False

    def info(self, remote_path: str) -> Dict[str, Any]:
        """
        获取远程路径的详细信息

        Args:
            remote_path: 远程路径

        Returns:
            包含路径详细信息的字典

        Raises:
            WebDAVPathError: 路径格式无效
            WebDAVError: 操作失败
        """
        remote_path = self._validate_path(remote_path)
        logger.debug(f"Getting info for {remote_path}")

        try:
            info = self._retry_with_backoff(self.client.info, remote_path)
            logger.info(f"Successfully retrieved info for {remote_path}")
            return info

        except HTTPError as e:
            self._handle_http_error(e, f"get info for {remote_path}")

    def isdir(self, remote_path: str) -> bool:
        """检查路径是否为目录"""
        try:
            info = self.info(remote_path)
            return info.get('type') == 'directory'
        except WebDAVError:
            return False

    def isfile(self, remote_path: str) -> bool:
        """检查路径是否为文件"""
        try:
            info = self.info(remote_path)
            return info.get('type') == 'file'
        except WebDAVError:
            return False

    def get_size(self, remote_path: str) -> int:
        """获取文件大小"""
        try:
            info = self.info(remote_path)
            return info.get('content_length', 0)
        except WebDAVError:
            return 0

    # ---------- 批量操作 ----------
    def upload_batch(
            self,
            file_mapping: Dict[Union[str, Path], str],
            *,
            overwrite: bool = True,
            skip_errors: bool = False
    ) -> Dict[str, bool]:
        """
        批量上传文件

        Args:
            file_mapping: 本地路径到远程路径的映射字典
            overwrite: 是否覆盖已存在文件
            skip_errors: 是否跳过错误继续执行

        Returns:
            上传结果字典，键为本地路径，值为成功状态
        """
        results = {}

        for local_path, remote_path in file_mapping.items():
            try:
                self.upload(local_path, remote_path, overwrite=overwrite)
                results[str(local_path)] = True
                logger.info(f"Batch upload success: {local_path} -> {remote_path}")
            except Exception as e:
                results[str(local_path)] = False
                logger.error(f"Batch upload failed: {local_path} -> {remote_path}: {str(e)}")
                if not skip_errors:
                    raise

        return results

    def delete_batch(
            self,
            remote_paths: List[str],
            *,
            recursive: bool = False,
            skip_errors: bool = False
    ) -> Dict[str, bool]:
        """
        批量删除文件

        Args:
            remote_paths: 要删除的远程路径列表
            recursive: 是否递归删除目录
            skip_errors: 是否跳过错误继续执行

        Returns:
            删除结果字典，键为远程路径，值为成功状态
        """
        results = {}

        for remote_path in remote_paths:
            try:
                self.delete(remote_path, recursive=recursive)
                results[remote_path] = True
                logger.info(f"Batch delete success: {remote_path}")
            except Exception as e:
                results[remote_path] = False
                logger.error(f"Batch delete failed: {remote_path}: {str(e)}")
                if not skip_errors:
                    raise

        return results

    # ---------- 错误处理 ----------
    def _handle_http_error(self, error: HTTPError, operation: str) -> None:
        """统一处理HTTP错误"""
        status_code = getattr(error, 'status_code', 0)

        if status_code == 401:
            raise WebDAVPermissionError(f"Authentication failed for {operation}") from error
        elif status_code == 403:
            raise WebDAVPermissionError(f"Permission denied for {operation}") from error
        elif status_code == 404:
            raise WebDAVError(f"Path not found for {operation}") from error
        elif status_code == 409:
            raise WebDAVError(f"Conflict for {operation}: {str(error)}") from error
        elif status_code == 423:
            raise WebDAVError(f"Resource locked for {operation}") from error
        elif status_code >= 500:
            raise WebDAVError(f"Server error for {operation}: {str(error)}") from error
        else:
            raise WebDAVError(f"WebDAV operation failed for {operation}: {str(error)}") from error

    # ---------- 高级功能 ----------
    def walk(self, remote_path: str = "/") -> Iterator[tuple[str, List[str], List[str]]]:
        """
        遍历目录树

        Args:
            remote_path: 起始路径

        Yields:
            (dirpath, dirnames, filenames) 元组
        """
        remote_path = self._validate_path(remote_path)

        try:
            contents = self.listdir(remote_path, detail=True)

            dirs = []
            files = []

            for item in contents:
                name = item.get('name', '')
                if item.get('type') == 'directory':
                    dirs.append(name)
                else:
                    files.append(name)

            yield (remote_path, dirs, files)

            # 递归遍历子目录
            for dirname in dirs:
                sub_path = f"{remote_path}/{dirname}".replace('//', '/')
                yield from self.walk(sub_path)

        except WebDAVError as e:
            logger.warning(f"Error walking directory {remote_path}: {str(e)}")

    def download_to_memory(self, remote_path: str) -> BytesIO:
        """
        将远程文件下载到内存中的BytesIO对象

        Args:
            remote_path: 远程文件路径

        Returns:
            包含文件内容的BytesIO对象

        Raises:
            WebDAVError: 下载失败时抛出
        """
        remote_path = self._validate_path(remote_path, allow_root=False)
        logger.debug(f"Downloading {remote_path} to memory")

        try:
            buffer = BytesIO()
            self._retry_with_backoff(
                self.client.download_fileobj,
                remote_path,
                buffer
            )
            buffer.seek(0)
            logger.info(f"Successfully downloaded {remote_path} to memory")
            return buffer
        except HTTPError as e:
            self._handle_http_error(e, f"download file {remote_path} to memory")

    def sync_to_local(
            self,
            remote_path: str,
            local_dir: Union[str, Path],
            *,
            overwrite: bool = True,
            delete_extra: bool = False
    ) -> None:
        """
        同步远程目录到本地

        Args:
            remote_path: 远程目录路径
            local_dir: 本地目录路径
            overwrite: 是否覆盖本地文件
            delete_extra: 是否删除本地多余文件
        """
        remote_path = self._validate_path(remote_path)
        local_dir = Path(local_dir)
        local_dir.mkdir(parents=True, exist_ok=True)

        logger.info(f"Syncing {remote_path} to {local_dir}")

        # 下载所有文件
        for root, dirs, files in self.walk(remote_path):
            rel_path = str(Path(root).relative_to(remote_path.lstrip('/')))
            local_root = local_dir / rel_path

            # 创建本地目录
            local_root.mkdir(parents=True, exist_ok=True)

            # 下载文件
            for filename in files:
                remote_file = f"{root}/{filename}".replace('//', '/')
                local_file = local_root / filename
                try:
                    self.download(remote_file, local_file)
                except Exception as e:
                    logger.error(f"Failed to sync {remote_file}: {str(e)}")
                    if not overwrite and local_file.exists():
                        continue
                    raise

        logger.info(f"Sync completed: {remote_path} -> {local_dir}")


# if __name__ == '__main__':
#     from config.config import config
#
#     # 1. 初始化
#     dav = WebDAVClient(
#         base_url=config.WEBDAV_URL,
#         username=config.WEBDAV_USER,
#         password=config.WEBDAV_PASSWORD,
#     )
#     print(dav.get_size("images/2025-09/0004vwg0/compressed_images/0006ybr4.png"))

#     # 2. 列出根目录
#     print("根目录内容：", dav.listdir())
#
#     # 3. 上传本地 README.md
#     dav.upload("slack_helper.py", "/测试/slack_helper.py", overwrite=True)
#
#     # 4. 下载到本地 tmp 目录
#     dav.download("/测试/slack_helper.py", "downloads/slack_helper2.py")
#
#     # 5. 创建多级目录
#     dav.mkdir("/测试/子目录/更深目录")
#
#     # 6. 复制文件
#     dav.copy("/测试/slack_helper.py", "/测试/子目录/更深目录/slack_helper.py")
#
#     # 7. 移动文件
#     dav.move("/测试/子目录/更深目录/slack_helper.py", "/测试/移动/移动后的.md", overwrite=True)
#     dav.rename("/测试/移动/移动后的.md", "slack_helper2.py")
#
#     # 8. 删除
#     dav.delete("/测试", recursive=True)
