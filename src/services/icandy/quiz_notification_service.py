#!/usr/bin/env python3
import datetime
from typing import List, Dict, Any, Optional

from src.config.config import config
from src.core.logger import logger
from src.api.lark_client import LarkClient
from src.services.icandy.lark_notifier import LarkNotifier
from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient


class QuizNotificationService:
    """
    测验通知服务类
    
    负责向飞书发送实时数据通知和收入通知
    """
    
    # 测验状态常量
    QUIZ_STATUS_AD_WATCHED = 2  # 已观看广告状态
    
    # 实时通知时间阈值
    REALTIME_NOTICE_HOUR_THRESHOLD = 0      # 小时阈值
    REALTIME_NOTICE_MINUTE_THRESHOLD = 30   # 分钟阈值
    
    # 收入通知时间阈值
    INCOME_NOTICE_HOUR_THRESHOLD = 8        # 小时阈值
    
    # 飞书模板配置
    TEMPLATE_ID = "AAqIt9eOr2s2j"
    TEMPLATE_VERSION = "1.0.6"

    def __init__(self, redis_client=None):
        """
        初始化测验通知服务
        
        Args:
            redis_client: Redis客户端实例，可选
        """
        self.lark_client = LarkClient(redis_client)
        self.notifier = LarkNotifier(redis_client)
        self.db_client = ICandyQuizDBClient()

    def _get_target_date_for_realtime_notice(self) -> tuple[str, str]:
        """
        获取实时通知的目标日期和标题
        
        根据当前时间判断是发送今日数据还是昨日数据
        00:00-00:30之间发送昨日数据，其他时间发送今日数据
        
        Returns:
            tuple: (目标日期ISO格式字符串, 通知标题)
        """
        current_time = datetime.datetime.now().time()
        today = datetime.date.today()
        yesterday = today - datetime.timedelta(days=1)
        
        if (datetime.time(0, 0) <= current_time < 
            datetime.time(self.REALTIME_NOTICE_HOUR_THRESHOLD, self.REALTIME_NOTICE_MINUTE_THRESHOLD)):
            return yesterday.isoformat(), "趣测萌盒-昨日汇总数据"
        else:
            return today.isoformat(), "趣测萌盒-实时数据监控"

    def _get_target_date_for_income_notice(self) -> str:
        """
        获取收入通知的目标日期
        
        08:00之前发送前天的收入，08:00之后发送昨天的收入
        
        Returns:
            str: 目标日期ISO格式字符串
        """
        current_time = datetime.datetime.now()
        if current_time.hour < self.INCOME_NOTICE_HOUR_THRESHOLD:
            return (current_time.date() - datetime.timedelta(days=2)).isoformat()
        else:
            return (current_time.date() - datetime.timedelta(days=1)).isoformat()

    def _make_table_row(self, position_id: int, quiz_id: str, 
                       ad_read_request: int, ad_watched: int, 
                       col_watched_per: float) -> Dict[str, str]:
        """
        创建表格行数据
        
        Args:
            position_id: 排名ID，0表示汇总行
            quiz_id: 测验ID
            ad_read_request: 广告请求次数
            ad_watched: 广告观看次数
            col_watched_per: 观看比例
            
        Returns:
            Dict[str, str]: 表格行数据字典
        """
        return {
            "position_id": f"{'--' if position_id == 0 else position_id}",
            "quiz_id": f"{quiz_id}",
            "ad_read_request": f"{ad_read_request}",
            "ad_watched": f"{ad_watched}",
            "col_watched_per": f"{col_watched_per * 100:.0f}%"
        }

    def _build_notice_table_ad(self, top5_quiznos: List[tuple], data_date: str) -> List[Dict[str, str]]:
        """
        构建广告通知表格数据
        
        Args:
            top5_quiznos: 前5名测验列表，每个元素为(quiz_no, count)元组
            data_date: 数据日期
            
        Returns:
            List[Dict[str, str]]: 表格行数据列表
        """
        notice_table_ad = []
        
        for i, (quizno, count) in enumerate(top5_quiznos, start=1):
            quizno_start_count = self.db_client.get_quiz_total_session_count(quizno, data_date)
            rate = count / quizno_start_count if quizno_start_count > 0 else 0
            notice_table_ad.append(
                self._make_table_row(i, quizno, quizno_start_count, count, rate)
            )
        
        return notice_table_ad

    def _build_realtime_notice_content(self, title: str, data_date: str) -> Dict[str, Any]:
        """
        构建实时通知内容
        
        Args:
            title: 通知标题
            data_date: 数据日期
            
        Returns:
            Dict[str, Any]: 飞书消息内容
        """
        total_quiz_start_count = self.db_client.get_quiz_total_count_by_date(data_date)
        quiz_ad_watched_count = self.db_client.get_status_count_by_date(
            self.QUIZ_STATUS_AD_WATCHED, data_date
        )
        top5_quiznos = self.db_client.get_top5_quiznos_by_date(
            self.QUIZ_STATUS_AD_WATCHED, data_date
        )
        
        notice_table_ad = self._build_notice_table_ad(top5_quiznos, data_date)
        
        total_rate = (quiz_ad_watched_count / total_quiz_start_count 
                     if total_quiz_start_count > 0 else 0)
        notice_table_ad.append(
            self._make_table_row(0, "汇总", total_quiz_start_count, 
                               quiz_ad_watched_count, total_rate)
        )

        return {
            "type": "template",
            "data": {
                "template_id": self.TEMPLATE_ID,
                "template_version_name": self.TEMPLATE_VERSION,
                "template_variable": {
                    "notice_head_text": title,
                    "notice_subhead_text": f"时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                    "notice_table_ad": notice_table_ad,
                    "notice_footer": "如果有任何问题，请联系支持团队。"
                }
            }
        }

    def send_notice_by_realtime_data(self, chat_id: Optional[str] = None) -> None:
        """
        发送实时数据通知
        
        根据当前时间向指定飞书群组发送测验实时数据或昨日汇总数据
        
        Args:
            chat_id: 飞书群组ID，如果为None则从配置中读取
        """
        if chat_id is None:
            chat_id = getattr(config, 'LARK_REALTIME_CHAT_ID', 'oc_305fde4b422cfdc41dde6002cc7978f0')
        
        try:
            data_date, title = self._get_target_date_for_realtime_notice()
            json_content = self._build_realtime_notice_content(title, data_date)
            self.lark_client.send_interactive_message(chat_id, "chat_id", json_content)
            logger.info(f"实时数据通知发送成功，日期：{data_date}")
        except Exception as e:
            logger.error(f'发送实时数据通知错误: {e}', exc_info=True)

    def send_income_notice(self, chat_id: Optional[str] = None) -> None:
        """
        发送收入通知
        
        根据当前时间向指定飞书群组发送收入数据
        
        Args:
            chat_id: 飞书群组ID，如果为None则从配置中读取
        """
        if chat_id is None:
            chat_id = getattr(config, 'LARK_INCOME_CHAT_ID', 'oc_3b7ab671b43049c826e169de891f1b50')
        
        try:
            target_date = self._get_target_date_for_income_notice()
            target_income = self.db_client.get_income_by_date(target_date) or 0
            
            title = "趣测萌盒-收入结算通知"
            # 使用加粗替代反引号，避免渲染问题
            content = f"📅 **日期**: {target_date}\n💰 **昨日总收入**: **{target_income}** 元"
            
            if self.notifier.notify(
                title=title, 
                content=content,
                level="success",
                chat_id=chat_id
            ):
                logger.info(f"收入通知发送成功，日期：{target_date}，收入：{target_income}元")
            else:
                logger.error(f"收入通知发送失败，请检查飞书后台日志，日期：{target_date}")
        except Exception as e:
            logger.error(f'发送收入通知错误: {e}', exc_info=True)
