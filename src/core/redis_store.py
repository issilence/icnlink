"""Redis 连接与键值读写删封装（业务代码请用本模块，避免各处直接 new 连接）。"""
from __future__ import annotations

from typing import Optional, Union

import redis

from src.core.logger import logger


class RedisStore:
    """Redis 存储封装类"""

    _instances: dict[int, redis.Redis] = {}

    @classmethod
    def get_client(cls, db: Optional[int] = None) -> redis.Redis:
        """获取 Redis 客户端单例"""
        from src.config.config import config as cfg

        target_db = int(cfg.REDIS_DB) if db is None else int(db)

        if target_db not in cls._instances:
            pool = redis.ConnectionPool(
                host=cfg.REDIS_HOST,
                port=int(cfg.REDIS_PORT),
                password=cfg.REDIS_PASSWORD or None,
                db=target_db,
                decode_responses=True,
                max_connections=int(cfg.get("REDIS_MAX_CONNECTIONS", 50)),
                socket_connect_timeout=5,
                socket_timeout=5,
                retry_on_timeout=True,
                health_check_interval=30,
            )
            client = redis.Redis(connection_pool=pool)
            client.ping()
            cls._instances[target_db] = client
            logger.info(
                "Redis 连接已初始化 host={} port={} db={}",
                cfg.REDIS_HOST,
                cfg.REDIS_PORT,
                target_db,
            )
        return cls._instances[target_db]


def get_redis_client(db: Optional[int] = None) -> redis.Redis:
    """返回使用共享连接池的 Redis 客户端。"""
    return RedisStore.get_client(db)


def redis_get(key: str, *, db: Optional[int] = None) -> Optional[str]:
    """读取字符串键；键不存在返回 None。"""
    try:
        val = get_redis_client(db).get(key)
        return val if val is None else str(val)
    except Exception as e:
        logger.warning("Redis GET 失败 key={}: {}", key, e)
        return None


def redis_set(
    key: str,
    value: Union[str, int, float],
    *,
    ex: Optional[int] = None,
    db: Optional[int] = None,
    nx: bool = False,
) -> bool:
    """写入字符串键。ex 为过期秒数；nx=True 表示仅当键不存在时写入。"""
    try:
        return bool(get_redis_client(db).set(key, value, ex=ex, nx=nx))
    except Exception as e:
        logger.warning("Redis SET 失败 key={}: {}", key, e)
        return False


def redis_setex(key: str, seconds: int, value: Union[str, int, float], *, db: Optional[int] = None) -> bool:
    """写入带过期时间的键。"""
    try:
        return bool(get_redis_client(db).setex(key, seconds, value))
    except Exception as e:
        logger.warning("Redis SETEX 失败 key={}: {}", key, e)
        return False


def redis_delete(key: str, *, db: Optional[int] = None) -> int:
    """删除键。"""
    try:
        return int(get_redis_client(db).delete(key))
    except Exception as e:
        logger.warning("Redis DELETE 失败 key={}: {}", key, e)
        return 0


def redis_exists(key: str, *, db: Optional[int] = None) -> bool:
    """检查键是否存在。"""
    try:
        return bool(get_redis_client(db).exists(key))
    except Exception as e:
        logger.warning("Redis EXISTS 失败 key={}: {}", key, e)
        return False


def redis_incr(key: str, amount: int = 1, *, db: Optional[int] = None) -> Optional[int]:
    """累加。"""
    try:
        return get_redis_client(db).incr(key, amount)
    except Exception as e:
        logger.warning("Redis INCR 失败 key={}: {}", key, e)
        return None


def redis_expire(key: str, seconds: int, *, db: Optional[int] = None) -> bool:
    """设置过期时间。"""
    try:
        return bool(get_redis_client(db).expire(key, seconds))
    except Exception as e:
        logger.warning("Redis EXPIRE 失败 key={}: {}", key, e)
        return False


def redis_ttl(key: str, *, db: Optional[int] = None) -> int:
    """获取剩余生存时间。"""
    try:
        return int(get_redis_client(db).ttl(key))
    except Exception as e:
        logger.warning("Redis TTL 失败 key={}: {}", key, e)
        return -2
