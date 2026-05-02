import io
import oss2
from typing import Optional

from webdav4.client import Client as DavClient
from src.core.logger import logger


class WebDAV2OSS:
    """把 WebDAV 指定文件上传到阿里云 OSS"""
    def __init__(
            self,
            dav_base_url: str,
            dav_user: str,
            dav_pwd: str,
            oss_endpoint: str,
            oss_bucket: str,
            oss_ak: str,
            oss_sk: str,
            *,
            verify_ssl: bool = True,
            timeout: float = 60.0,
    ):
        self.dav = DavClient(
            dav_base_url.rstrip("/") + "/",
            auth=(dav_user, dav_pwd),
            verify=verify_ssl,
            timeout=timeout,
            )
        auth = oss2.Auth(oss_ak, oss_sk)
        self.bucket = oss2.Bucket(auth, oss_endpoint, oss_bucket)

    def upload(
            self,
            dav_path: str,
            oss_key: str,
            *,
            part_size: int = 10 * 1024 * 1024,
            progress_callback: Optional[callable] = None,
    ) -> str:
        """将 WebDAV 文件上传到 OSS，返回 OSS 的 eTag"""
        if not self.dav.exists(dav_path):
            raise FileNotFoundError(f"WebDAV 文件不存在: {dav_path}")

        size = self.dav.info(dav_path)["content_length"]

        if size < part_size:
            buf = io.BytesIO()
            self.dav.download_fileobj(dav_path, buf)
            buf.seek(0)
            result = self.bucket.put_object(
                oss_key, buf, progress_callback=progress_callback
            )
            return result.etag

        upload_id = self.bucket.init_multipart_upload(oss_key).upload_id
        parts = []

        with self.dav.open(dav_path, "rb") as dav_stream:
            part_number = 1
            while True:
                chunk = dav_stream.read(part_size)
                if not chunk:
                    break
                resp = self.bucket.upload_part(
                    oss_key, upload_id, part_number, chunk
                )
                parts.append(oss2.models.PartInfo(part_number, resp.etag))
                part_number += 1

        result = self.bucket.complete_multipart_upload(
            oss_key, upload_id, parts
        )
        return result.etag


# ---------------------- 演示 ----------------------
# if __name__ == "__main__":
#     from tqdm import tqdm
#     from src.config.config import config
#
#     # 也可以改写成 argparse
#     tool = WebDAV2OSS(
#         dav_base_url=config.WEBDAV_URL,
#         dav_user=config.WEBDAV_USER,
#         dav_pwd=config.WEBDAV_PASSWORD,
#         oss_endpoint=config.OSS_ENDPOINT,
#         oss_bucket=config.OSS_BUCKET_NAME,
#         oss_ak=config.OSS_ACCESS_KEY_ID,
#         oss_sk=config.OSS_ACCESS_KEY_SECRET
#     )
#
#     # 3. 指定要上传的文件路径
#     dav_file = "11 (1).png"  # WebDAV 中的文件（相对于根目录）
#     oss_object_key = "images/11 (1).png"  # OSS 中的目标 key
#
#     # 4. 执行上传
#     with tqdm(unit="B", unit_scale=True, desc="上传") as bar:
#         def progress_callback(consumed_bytes, total_bytes):
#             bar.total = total_bytes
#             bar.update(consumed_bytes - bar.n)
#
#
#         etag = tool.upload(dav_file, oss_object_key, progress_callback=progress_callback)
#         print("上传完成，OSS eTag:", etag)
