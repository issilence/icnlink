# -*- coding: utf-8 -*-
"""GPU 串行锁工具 - 确保 Comfy 与 TTS 任务互斥执行"""
from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from typing import Optional

from src.core.logger import logger
from src.services.icandy.extensions import redis_client


class GPUSerialLock:
    """基于 Redis 的 GPU 串行锁，确保 Comfy 与 TTS 任务不会并发占用 GPU"""
    
    LOCK_KEY = "icandy:resource:gpu_serial_lock"
    DEFAULT_TTL_SECONDS = 180  # 默认锁超时改为 3 分钟，防止死锁时间过长
    
    def __init__(self, lock_ttl: int = DEFAULT_TTL_SECONDS):
        self.lock_ttl = lock_ttl
        self.lock_value: Optional[str] = None
        
    def acquire(self, task_type: str = "unknown", task_id: str = "") -> bool:
        """
        尝试获取 GPU 锁
        
        Args:
            task_type: 任务类型标识 (comfy/tts)
            task_id: 任务 ID
            
        Returns:
            bool: 是否成功获取锁
        """
        self.lock_value = f"{task_type}:{task_id}:{uuid.uuid4().hex[:8]}"
        
        try:
            # NX: 仅当 key 不存在时才设置
            # EX: 设置过期时间
            acquired = redis_client.set(
                self.LOCK_KEY,
                self.lock_value,
                nx=True,
                ex=self.lock_ttl
            )
            
            if acquired:
                logger.info(f"[GPU_LOCK] 成功获取锁 | task={task_type}:{task_id} | value={self.lock_value}")
                return True
            else:
                # 锁已被占用，查询当前持有者
                current_holder = redis_client.get(self.LOCK_KEY)
                logger.warning(f"[GPU_LOCK] 锁被占用 | 当前持有者={current_holder} | 等待中...")
                return False
                
        except Exception as e:
            logger.error(f"[GPU_LOCK] 获取锁异常: {e}")
            return False
    
    def release(self) -> bool:
        """
        释放 GPU 锁（仅释放自己持有的锁）
        
        Returns:
            bool: 是否成功释放
        """
        if not self.lock_value:
            logger.warning("[GPU_LOCK] 释放失败: 未持有锁")
            return False
            
        try:
            # 使用 Lua 脚本确保原子性：仅当值匹配时才删除
            lua_script = """
            if redis.call("get", KEYS[1]) == ARGV[1] then
                return redis.call("del", KEYS[1])
            else
                return 0
            end
            """
            result = redis_client.eval(lua_script, 1, self.LOCK_KEY, self.lock_value)
            
            if result:
                logger.info(f"[GPU_LOCK] 成功释放锁 | value={self.lock_value}")
                self.lock_value = None
                return True
            else:
                current = redis_client.get(self.LOCK_KEY)
                logger.warning(f"[GPU_LOCK] 释放失败: 锁值不匹配 | 当前={current} | 预期={self.lock_value}")
                return False
                
        except Exception as e:
            logger.error(f"[GPU_LOCK] 释放锁异常: {e}")
            return False
    
    def wait_and_acquire(
        self,
        task_type: str = "unknown",
        task_id: str = "",
        timeout: int = 300,
        poll_interval: float = 1.0
    ) -> tuple[bool, float]:
        """
        等待并获取 GPU 锁（带超时）
        
        Args:
            task_type: 任务类型
            task_id: 任务 ID
            timeout: 最大等待时间（秒）
            poll_interval: 轮询间隔（秒）
            
        Returns:
            tuple: (是否成功, 等待时长秒)
        """
        start_time = time.time()
        
        while time.time() - start_time < timeout:
            if self.acquire(task_type, task_id):
                wait_time = time.time() - start_time
                return True, wait_time
            time.sleep(poll_interval)
        
        wait_time = time.time() - start_time
        logger.error(f"[GPU_LOCK] 等待超时 | task={task_type}:{task_id} | 等待={wait_time:.2f}s")
        return False, wait_time
    
    def get_current_holder(self) -> Optional[str]:
        """查询当前锁持有者"""
        try:
            return redis_client.get(self.LOCK_KEY)
        except Exception as e:
            logger.error(f"[GPU_LOCK] 查询持有者失败: {e}")
            return None


@contextmanager
def gpu_serial_lock(
    task_type: str,
    task_id: str,
    timeout: int = 300,
    lock_ttl: int = 3600
):
    """
    GPU 串行锁上下文管理器
    
    Usage:
        with gpu_serial_lock("tts", task_id, timeout=300):
            # 执行 GPU 任务
            result = model.generate(...)
    """
    lock = GPUSerialLock(lock_ttl=lock_ttl)
    acquired, wait_time = lock.wait_and_acquire(task_type, task_id, timeout=timeout)
    
    if not acquired:
        raise TimeoutError(f"无法获取 GPU 锁，等待超时 {timeout}s")
    
    try:
        yield wait_time
    finally:
        lock.release()
