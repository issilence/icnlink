import json

from src.config.config import config
from src.database.db_client import DBClient
from src.core.logger import logger


class DBDonkeyQuizClient:
    def __init__(self):
        self.donkey_config = {
            "host": config.DONKEY_MYSQL_HOST,
            "port": config.DONKEY_MYSQL_PORT,
            "user": config.DONKEY_MYSQL_USER,
            "password": config.DONKEY_MYSQL_PASSWORD,
            "database": config.DONKEY_MYSQL_DB,
            "charset": config.DONKEY_MYSQL_CHARSET,
        }

    def get_total_event_count_by_date(self, date, event_name='quiz_start'):
        """获取所有指定事件的数量"""
        try:
            db_client = DBClient(self.donkey_config)
            sql = "SELECT COUNT(*) FROM events WHERE event_name = %s AND DATE(event_time) = %s"
            rs = db_client.query_one(sql, (event_name,date,))
            return rs[0] if rs else 0
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
        return 0


    def get_top5_quizIds_by_date(self, date, event_name='quiz_ad_watched'):
        """获取最多5个完成指定事件的数量"""
        try:
            db_client = DBClient(self.donkey_config)
            sql = """
                SELECT properties, COUNT(*) as cnt 
                FROM events 
                WHERE DATE(event_time) = %s 
                AND event_name = %s 
                GROUP BY properties
                ORDER BY cnt DESC 
                LIMIT 5
            """
            rs = db_client.query_all(sql, (date,event_name,))
            return [(row[0], row[1]) for row in rs] if rs else []
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
        return []


    def get_quiz_info_by_title(self, title):
        """根据title查询quiz_info是否有重复题目"""
        try:
            db_client = DBClient(self.donkey_config)
            sql = "SELECT * FROM quiz_info WHERE quiz_name = %s"
            rs = db_client.query_one(sql, (title,))
            return rs if rs else None
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return None


    def insert_quiz_data(self, quiz_data):
        """将单个测验数据插入数据库"""
        try:
            # 准备插入数据
            quiz_id = quiz_data['quiz_id']
            quiz_name = quiz_data['title']
            quiz_sub_name = quiz_data['description']
            quiz_image = quiz_data['image']
            question = json.dumps(quiz_data['questions'], ensure_ascii=False)
            question_result = json.dumps(quiz_data['results'], ensure_ascii=False)

            # SQL 插入语句
            sql = """
                    INSERT INTO quiz_info 
                    (quiz_id, quiz_name, quiz_sub_name, quiz_image, question, question_result) 
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                    quiz_name = VALUES(quiz_name),
                    quiz_sub_name = VALUES(quiz_sub_name),
                    quiz_image = VALUES(quiz_image),
                    question = VALUES(question),
                    question_result = VALUES(question_result),
                    updated_at = CURRENT_TIMESTAMP
                    """

            db_client = DBClient(self.donkey_config)
            db_client.execute_dml(sql, [(quiz_id, quiz_name, quiz_sub_name, quiz_image, question, question_result)])
            logger.info(f"成功导入测验: {quiz_id} - {quiz_name}")
            return True
        except Exception as e:
            logger.error(f"【数据库错误】: {e}")
            return False