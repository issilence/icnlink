from typing import Any, Dict, List, Optional, Tuple, Union

import pymysql
from pymysql.cursors import Cursor

from src.core.logger import logger


class DBClient:
    """PyMySQL数据库客户端封装类

    处理数据库连接和执行,支持自动资源管理
    """

    def __init__(self, sql_config: Dict[str, Any]) -> None:
        """初始化DBClient实例

        Args:
            sql_config: 包含数据库连接参数的字典
        """
        self.sql_config = sql_config
        self.con: Optional[pymysql.Connection] = None
        self.cur: Optional[Cursor] = None

    def __enter__(self) -> "DBClient":
        """进入上下文时建立数据库连接"""
        try:
            self.con = pymysql.connect(**self.sql_config)
            self.cur = self.con.cursor()
        except pymysql.Error as e:
            logger.error(f"Failed to connect to database: {e}")
            raise
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """退出上下文时关闭数据库连接"""
        self.close()

    def close(self) -> None:
        """关闭数据库连接和游标"""
        try:
            if self.cur:
                self.cur.close()
            if self.con:
                self.con.close()
        except pymysql.Error as e:
            logger.error(f"Error closing database connection: {e}")
        finally:
            self.cur = None
            self.con = None

    def execute_dml(self, sql: str, args: List[Union[Tuple, Dict]]) -> None:
        """执行数据操作语言(DML)语句

        Args:
            sql: 要执行的SQL语句
            args: 与SQL语句一起执行的参数列表
        """
        try:
            # 如果连接已关闭则重新连接(不使用上下文管理器时)
            # 这是为了保持向后兼容性,但理想情况下应使用上下文管理器
            if not self.con or not self.con.open:
                self.con = pymysql.connect(**self.sql_config)
                self.cur = self.con.cursor()

            # 执行SQL
            for arg in args:
                self.cur.execute(sql, arg)
            
            # 提交事务
            self.con.commit()
        except Exception as e:
            logger.error(f"执行DML时出错: {e}")
            if self.con:
                self.con.rollback()
            raise
        finally:
            # 仅在不在上下文管理器中时关闭(简单启发式)
            # 为了与期望自动关闭的现有代码保持向后兼容
            if not self.con:
                self.close()

    def query_one(self, sql: str, arg: Union[Tuple, Dict, Any] = None) -> Optional[Any]:
        """从数据库查询单条记录

        Args:
            sql: SQL查询语句
            arg: SQL查询的参数

        Returns:
            查询结果,如果发生错误则返回None
        """
        try:
            if not self.con or not self.con.open:
                self.con = pymysql.connect(**self.sql_config)
                self.cur = self.con.cursor()

            self.cur.execute(sql, arg)
            rs = self.cur.fetchone()
            return rs
        except Exception as e:
            logger.error(f"查询单条记录时出错: {e}")
            return None
        finally:
            # 向后兼容:如果不是外部管理则自动关闭
            if not self.con:  # 弱检查,但目前足够
                self.close()

    def query_all(self, sql: str, args: Union[Tuple, Dict] = None) -> Optional[Tuple]:
        """从数据库查询所有记录

        Args:
            sql: SQL查询语句
            args: SQL查询的参数

        Returns:
            查询结果,如果发生错误则返回None
        """
        try:
            if not self.con or not self.con.open:
                self.con = pymysql.connect(**self.sql_config)
                self.cur = self.con.cursor()

            self.cur.execute(sql, args or ())
            rs = self.cur.fetchall()
            return rs
        except Exception as e:
            logger.error(f"查询所有记录时出错: {e}")
            return None
        finally:
            if not self.con:
                self.close()