# -*- coding: utf-8 -*-

from src.config.config import config
from src.core.logger import logger
from src.database.db_client import DBClient

class ICandyQuizDBClient:
    def __init__(self):
        self.icandy_config = {
            "host": config.MYSQL_HOST,
            "port": int(config.MYSQL_PORT),
            "user": config.MYSQL_USER,
            "password": config.MYSQL_PASSWORD,
            "database": config.MYSQL_DB,
            "charset": config.MYSQL_CHARSET,
        }

    # 获取所有事件数量
    def get_quiz_total_count_by_date(self, date):
        try:
            db_client = DBClient(self.icandy_config)
            sql = "SELECT COUNT(*) FROM ks_quiz_session WHERE DATE(create_time) = %s"
            rs = db_client.query_one(sql, (date,))
            return rs[0] if rs else 0
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return 0

    # 获取指定事件的数量
    def get_status_count_by_date(self, status, date):
        try:
            db_client = DBClient(self.icandy_config)
            sql = f"SELECT COUNT(*) FROM ks_quiz_session WHERE DATE(create_time) = %s AND status = %s"
            rs = db_client.query_one(sql, (date,status,))
            return rs[0] if rs else 0
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return 0

    # 获取最多5个完成指定事件
    def get_top5_quiznos_by_date(self, status, date):
        try:
            db_client = DBClient(self.icandy_config)
            sql = """
                SELECT quiz_no, COUNT(*) as cnt 
                FROM ks_quiz_session 
                WHERE DATE(create_time) = %s 
                AND status = %s 
                GROUP BY quiz_no 
                ORDER BY cnt DESC 
                LIMIT 5
            """
            rs = db_client.query_all(sql, (date, status,))
            return [(row[0], row[1]) for row in rs] if rs else []
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return []

    # 获取指定quiz_no、status、create_time的数量
    def get_quiz_session_count(self, quiz_no, status, create_time):
        try:
            db_client = DBClient(self.icandy_config)
            sql = "SELECT COUNT(*) FROM ks_quiz_session WHERE quiz_no = %s AND status = %s AND DATE(create_time) = %s"
            rs = db_client.query_one(sql, (quiz_no,status,create_time,))
            return rs[0] if rs else 0
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return 0

    # 获取指定quiz_no、create_time的数量
    def get_quiz_total_session_count(self, quiz_no, create_time):
        try:
            db_client = DBClient(self.icandy_config)
            sql = "SELECT COUNT(*) FROM ks_quiz_session WHERE quiz_no = %s AND DATE(create_time) = %s"
            rs = db_client.query_one(sql, (quiz_no, create_time,))
            return rs[0] if rs else 0
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return 0

    # 根据title查询quiz_info是否有重复题目
    def check_quiz_exist(self, quiz_no, title):
        try:
            db_client = DBClient(self.icandy_config)
            # 修改为同时匹配quiz_name（title）或quiz_no
            sql = "SELECT quiz_no FROM ks_quiz WHERE quiz_no = %s OR quiz_name = %s"
            # 参数调整为(title, quiz_no)
            rs = db_client.query_one(sql, (quiz_no, title, ))
            return rs if rs else None
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return None



    # 检查图片是否存在
    def check_quiz_image_exist(self, quiz_no):
        try:
            db_client = DBClient(self.icandy_config)
            sql = "SELECT * FROM ks_quiz  WHERE oss_img_url like %s and deleted = 0"
            rs = db_client.query_one(sql, (f"%{quiz_no}%",))
            # 存在记录返回True，否则返回False
            return bool(rs)
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            # 异常时返回False（表示不存在）
            return False

    # 获取所有没有图片的quiz_no
    def get_no_image_quiznos(self):
        try:
            db_client = DBClient(self.icandy_config)
            sql = "SELECT quiz_no,quiz_name FROM ks_quiz WHERE (oss_img_url IS NULL OR oss_img_url = '') and deleted = 0"
            rs = db_client.query_all(sql, ())
            return rs if rs else []
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return []

    # 获取指定quiz_no的提示词
    def get_quiz_prompt(self, quiz_no):
        try:
            db_client = DBClient(self.icandy_config)
            sql = "SELECT prompt,negative_prompt FROM ks_img_prompt WHERE quiz_no = %s"
            rs = db_client.query_one(sql, (quiz_no,))
            return rs if rs else (None,None)
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return (None, None)

    # 保存提示词
    def save_quiz_prompt(self, quiz_no, prompt, negative_prompt=""):
        try:
            db_client = DBClient(self.icandy_config)
            # 先检查是否存在，存在则更新，不存在则插入
            check_sql = "SELECT quiz_no FROM ks_img_prompt WHERE quiz_no = %s"
            if db_client.query_one(check_sql, (quiz_no,)):
                sql = "UPDATE ks_img_prompt SET prompt = %s, negative_prompt = %s WHERE quiz_no = %s"
                args = [(prompt, negative_prompt, quiz_no)]
            else:
                sql = "INSERT INTO ks_img_prompt (quiz_no, prompt, negative_prompt) VALUES (%s, %s, %s)"
                args = [(quiz_no, prompt, negative_prompt)]
            
            rs = db_client.execute_dml(sql, args)
            return True
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return False

    # 获取题目详情
    def get_quiz_by_no(self, quiz_no):
        try:
            db_client = DBClient(self.icandy_config)
            sql = "SELECT quiz_no, quiz_name FROM ks_quiz WHERE quiz_no = %s"
            rs = db_client.query_one(sql, (quiz_no,))
            return {"quiz_no": rs[0], "quiz_name": rs[1]} if rs else None
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return None

    # 插入日志
    # def insert_quiz_log(self, quiz_no, quiz_name, oper_url, oper_name, oper_type, oper_param,
    #                     json_result, status, error_msg,oper_time,cost_time):
    #     try:
    #         db_client = DBClient(self.icandy_config)
    #         sql = """
    #             INSERT INTO ks_quiz_publish_log (quiz_no, quiz_name, oper_url, oper_name, oper_type, oper_param,
    #             json_result, status, error_msg,oper_time,cost_time)
    #             VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    #         """
    #         rs = db_client.execute_dml(sql, [(quiz_no, quiz_name, oper_url, oper_name, oper_type, oper_param,
    #             json_result, status, error_msg,oper_time,cost_time)])
    #         return rs if rs else None
    #     except Exception as e:
    #         logger.error(f"【数据库错误】: {e}")
    #         return None

    def get_income_by_date(self, date):
        try:
            db_client = DBClient(self.icandy_config)
            sql = "SELECT SUM(cost_total) FROM ks_app_income WHERE DATE(income_date) = %s"
            rs = db_client.query_one(sql, (date,))
            return rs[0] if rs else 0
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return 0
    #
    # # 插入百宝妙妙屋图集
    # def insert_clubhouse_image_group(self,group_id, group_name, task_name, resources_name, compressed_path,
    #                                  original_path, compressed_size, original_size, resources_type, sort_order=0):
    #     try:
    #         db_client = DBClient(self.icandy_config)
    #         sql = """
    #             INSERT INTO zt_clubhouse_task_resources (group_id, group_name, task_name, resources_name, compressed_path,
    #                                  original_path, compressed_size, original_size, resources_type, sort_order, status)
    #             VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    #         """
    #         rs = db_client.execute_dml(sql, [(group_id, group_name, task_name, resources_name, compressed_path,
    #                                  original_path, compressed_size, original_size, resources_type, sort_order, "0")])
    #         return rs if rs else None
    #     except Exception as e:
    #         logger.error(f"【数据库错误】: {e}")
    #         return None
