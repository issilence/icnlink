"""Lsky Pro 图床客户端，支持 token 缓存、Redis 分布式锁防刷、429 指数退避重试。"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, Optional

import requests

from src.core.logger import logger
from src.core.redis_store import redis_delete, redis_get, redis_set

# Redis 中缓存时长（秒）。过短会增加登录次数，过长可能在服务端吊销 token 后仍误用缓存。
LSKY_TOKEN_REDIS_TTL = 3600 * 23
LSKY_TOKEN_REDIS_KEY_PREFIX = "icandy_tasks:lsky_pro:token"
# 分布式锁：防止多 worker 同时登录 Lsky 刷新 token 导致 429
LSKY_TOKEN_LOCK_KEY = "icandy_tasks:lsky_pro:token_refresh_lock"
LSKY_TOKEN_LOCK_TTL = 30  # 锁超时秒数，防止持锁进程崩溃后死锁

# 429 退避配置
LSKY_429_BASE_DELAY = 2   # 首次退避秒数
LSKY_429_MAX_RETRIES = 3  # 最多退避重试次数


class LskyProError(Exception):
    """Lsky Pro API 基础异常"""
    pass


class LskyProClient:
    """Lsky Pro 图床客户端

    支持多策略上传、token 自动获取与缓存。
    """

    def __init__(
        self,
        base_url: str,
        email: str,
        password: str,
        strategy_id: Optional[int] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.email = email
        self.password = password
        self.strategy_id = strategy_id
        self._token: Optional[str] = None
        self._force_next_token_login = False

    def _token_cache_key(self) -> str:
        digest = hashlib.sha256(f"{self.base_url}|{self.email}".encode()).hexdigest()[:32]
        return f"{LSKY_TOKEN_REDIS_KEY_PREFIX}:{digest}"

    def _acquire_lock(self) -> bool:
        """尝试获取分布式锁（SET NX EX），返回 True 表示拿到锁。"""
        return redis_set(LSKY_TOKEN_LOCK_KEY, "1", ex=LSKY_TOKEN_LOCK_TTL, nx=True)

    def _release_lock(self) -> None:
        """释放分布式锁。"""
        redis_delete(LSKY_TOKEN_LOCK_KEY)

    def _save_token_to_redis(self, token: str) -> None:
        key = self._token_cache_key()
        ok = redis_set(key, token, ex=LSKY_TOKEN_REDIS_TTL)
        if ok:
            logger.info("Lsky Pro Token 已写入 Redis")
        else:
            logger.warning("Lsky Pro Token 写入 Redis 失败（连接异常），将使用内存 token")

    def _clear_token_cache(self) -> None:
        self._token = None
        self._force_next_token_login = True
        redis_delete(self._token_cache_key())

    def _do_token_request(self) -> str:
        """真正发起登录请求，返回 token 字符串。 callers: 本方法不加锁。"""
        url = f"{self.base_url}/api/v1/tokens"
        resp = requests.post(
            url,
            json={"email": self.email, "password": self.password},
            headers={"Accept": "application/json"},
            timeout=20,
        )
        if resp.status_code == 429:
            resp.raise_for_status()
        resp.raise_for_status()
        data = resp.json()
        if not data.get("status"):
            raise LskyProError(f"获取 token 失败: {data.get('message')}")

        token = data.get("data", {}).get("token")
        if not token:
            raise LskyProError(f"响应中没有 token: {json.dumps(data, ensure_ascii=False)}")
        return token

    def _get_token_with_lock(self) -> str:
        """
        带分布式锁的 token 获取：
        1. 检查本地内存 token
        2. 查 Redis 缓存
        3. 抢锁 -> 登录 Lsky -> 写入 Redis -> 放锁
        4. 没抢到锁 -> 等待其他进程写入 -> 再读 Redis
        5. 遇到 429 -> 指数退避重试
        """
        # 1. 本地内存 token
        if self._token and not self._force_next_token_login:
            return self._token

        # 2. Redis 缓存
        if not self._force_next_token_login:
            cached = redis_get(self._token_cache_key())
            if cached:
                self._token = cached
                logger.debug("Lsky Pro 使用 Redis 缓存 Token")
                return self._token

        # 3. 尝试抢锁
        if self._acquire_lock():
            try:
                # 双检：抢到锁后再次确认 Redis 里是否已有（其他进程刚写完）
                cached = redis_get(self._token_cache_key())
                if cached:
                    self._token = cached
                    logger.debug("Lsky Pro 抢锁后复检发现 Redis 已有 Token，直接使用")
                    return self._token

                # 真正登录
                self._token = self._do_token_request()
                self._save_token_to_redis(self._token)
                self._force_next_token_login = False
                logger.info("Lsky Pro Token 登录成功（分布式锁保护）")
                return self._token
            finally:
                self._release_lock()
        else:
            # 4. 没抢到锁：等待其他进程写入后再读 Redis
            logger.debug("Lsky Pro 未抢到锁，等待其他进程写入 token...")
            for attempt in range(LSKY_429_MAX_RETRIES + 2):
                time.sleep(1.5)
                cached = redis_get(self._token_cache_key())
                if cached:
                    self._token = cached
                    logger.debug("Lsky Pro 等待后从 Redis 获取到 Token")
                    return self._token
            # 兜底：实在等不到，走登录（可能 Redis 全挂）
            logger.warning("Lsky Pro 等待 Redis token 超时，降级走直接登录")
            return self._do_token_request()

    def _get_token(self) -> str:
        """对外入口：对 _get_token_with_lock 做 429 指数退避包装。"""
        last_err: Exception | None = None
        for attempt in range(LSKY_429_MAX_RETRIES + 1):
            try:
                return self._get_token_with_lock()
            except LskyProError as e:
                err_str = str(e)
                if "429" in err_str or "Too Many Requests" in err_str:
                    last_err = e
                    delay = LSKY_429_BASE_DELAY * (2**attempt)
                    logger.warning(
                        "Lsky Pro 登录被限流 (429)，第 {} 次退避 {}s 后重试: {}",
                        attempt + 1,
                        delay,
                        e,
                    )
                    time.sleep(delay)
                else:
                    raise
            except Exception as e:
                logger.error("Lsky Pro 登录异常: {}", e)
                raise LskyProError(f"登录失败: {e}") from e
        # 所有退避都失败
        logger.error("Lsky Pro 登录 429 退避全部重试失败，最终错误: {}", last_err)
        raise LskyProError(f"登录失败（429 限流，所有重试均失败）: {last_err}")

    def upload(self, image_data: bytes | Path | str, filename: str) -> Dict[str, Any]:
        """上传图片到图床

        Args:
            image_data: 图片数据 (bytes) 或文件路径 (Path/str)
            filename: 文件名

        Returns:
            API 返回的数据字典
        """
        token = self._get_token()
        url = f"{self.base_url}/api/v1/upload"

        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        }

        files = {}
        if isinstance(image_data, (str, Path)):
            path = Path(image_data)
            if not path.exists():
                raise FileNotFoundError(f"图片不存在: {path}")
            f = path.open("rb")
            files = {"file": (filename, f, "image/jpeg")}
        else:
            files = {"file": (filename, image_data, "image/jpeg")}

        data = {}
        if self.strategy_id:
            data["strategy_id"] = self.strategy_id

        try:
            resp = requests.post(
                url,
                headers=headers,
                files=files,
                data=data,
                timeout=60,
            )
            if resp.status_code == 401:
                # Token 可能失效，清除缓存后重试一次
                self._clear_token_cache()
                return self.upload(image_data, filename)

            resp.raise_for_status()
            result = resp.json()

            if not result.get("status"):
                raise LskyProError(f"上传失败: {result.get('message')}")

            return result
        except Exception as e:
            logger.error("Lsky Pro 上传异常: {}", e)
            raise LskyProError(f"上传异常: {e}") from e
        finally:
            if isinstance(image_data, (str, Path)) and "f" in locals():
                f.close()

    def upload_get_link(self, image_data: bytes | Path | str, filename: str) -> str:
        """上传并直接返回图片的访问链接"""
        result = self.upload(image_data, filename)
        return result.get("data", {}).get("links", {}).get("url", "")


if __name__ == "__main__":
    pass
