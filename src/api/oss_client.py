import os

import oss2

from src.core.logger import logger

class OSSHelper:
    def __init__(self, access_key_id, access_key_secret, endpoint, bucket_name):
        """
        初始化OSS客户端
        :param access_key_id: OSS访问密钥ID
        :param access_key_secret: OSS访问密钥Secret
        :param endpoint: OSS服务节点（如：oss-cn-hangzhou.aliyuncs.com）
        :param bucket_name: 目标Bucket名称
        """
        # 验证必要参数
        if not all([access_key_id, access_key_secret, endpoint, bucket_name]):
            raise ValueError("OSS连接参数不完整，需提供access_key_id, access_key_secret, endpoint, bucket_name")

        # 创建认证对象和Bucket对象
        auth = oss2.Auth(access_key_id, access_key_secret)
        self.bucket = oss2.Bucket(auth, endpoint, bucket_name)

    def upload_file(self, local_file_path, oss_target_path):
        """
        上传本地文件到OSS
        :param local_file_path: 本地文件绝对路径（如：/data/report.pdf）
        :param oss_target_path: OSS目标路径（如：reports/202407/report.pdf）
        :return: 上传成功返回True，失败返回False
        """
        # 检查本地文件是否存在
        if not os.path.exists(local_file_path):
            logger.error(f"本地文件不存在: {local_file_path}")
            return False

        try:
            # 执行上传（使用分片上传支持大文件）
            result = oss2.resumable_upload(
                self.bucket,
                oss_target_path,
                local_file_path,
                multipart_threshold=10 * 1024 * 1024,  # 10MB以上使用分片
                part_size=1 * 1024 * 1024,              # 分片大小1MB
                progress_callback=self._upload_progress  # 上传进度回调
            )
            logger.info(f"文件上传成功 | 本地路径: {local_file_path} | OSS路径: {oss_target_path} | ETag: {result.etag}")
            return True
        except Exception as e:
            logger.error(f"文件上传失败 | 本地路径: {local_file_path} | OSS路径: {oss_target_path} | 错误: {str(e)}")
            return False

    def list_files_in_folder(self, oss_folder_path):
        """
        列出OSS指定文件夹下的所有文件（含子目录文件）
        :param oss_folder_path: OSS文件夹路径（需以/结尾，如：image/）
        :return: 文件路径列表（如：["image/file1.jpg", "image/subdir/file2.png"]）
        """
        # 自动补全文件夹路径的斜杠结尾
        if not oss_folder_path.endswith('/'):
            oss_folder_path += '/'

        try:
            logger.info(f"开始扫描OSS文件夹文件 | 目标路径: {oss_folder_path}")
            file_list = []
            # 使用ObjectIterator自动处理分页（默认最多1000条/页）
            for obj in oss2.ObjectIterator(self.bucket, prefix=oss_folder_path):
                # 排除文件夹自身虚拟对象（OSS无真实文件夹，仅通过路径模拟）
                if obj.key != oss_folder_path:
                    file_list.append(obj.key)
            logger.info(f"完成扫描OSS文件夹 | 目标路径: {oss_folder_path} | 找到文件数: {len(file_list)}")
            return file_list
        except Exception as e:
            logger.error(f"扫描OSS文件夹失败 | 目标路径: {oss_folder_path} | 错误详情: {str(e)}")
            return []

    def file_exists(self, oss_file_path):
        """
        检查OSS中指定文件是否存在
        :param oss_file_path: OSS文件完整路径（如：image/202407/report.pdf）
        :return: 存在返回True，不存在或出错返回False
        """
        if not oss_file_path:
            logger.error("OSS文件路径不能为空")
            return False

        try:
            # 直接调用OSS的object_exists接口（HEAD请求，轻量级检查）
            exists = self.bucket.object_exists(oss_file_path)
            # logger.debug(f"文件存在性检查结果 | 路径: {oss_file_path} | 存在: {exists}")
            return exists
        except Exception as e:
            # logger.error(f"文件存在性检查失败 | 路径: {oss_file_path} | 错误: {str(e)}")
            return False

    @staticmethod
    def _upload_progress(consumed_bytes, total_bytes):
        """上传进度回调（可选）"""
        if total_bytes:
            progress = int(100 * (consumed_bytes / total_bytes))
            logger.debug(f"上传进度: {progress}%")

