import json
import datetime

from src.config.config import config
from src.core.logger import logger
from src.api.slack_client import SlackHelper
from src.services.donkey.donkey_quiz_db_client import DBDonkeyQuizClient


class SlackDonkeyQuizClient:
    def __init__(self):
        self.donkey_slack_config = {
           'slack_post_url': config.DONKEY_SLACK_POST_URL,
           'slack_app_token': config.DONKEY_SLACK_APP_TOKEN,
           'slack_bot_token': config.DONKEY_SLACK_BOT_TOKEN,
           'slack_bot_id': config.DONKEY_SLACK_BOT_ID,
          'slack_channel_id': config.DONKEY_SLACK_CHANNEL_ID,
          'slack_allowed_channels': config.DONKEY_SLACK_ALLOWED_CHANNELS,
        }

    def send_notice_by_realtime_data(self, slack_channel_id):
        db_donkey = DBDonkeyQuizClient()
        slack_helper = SlackHelper(self.donkey_slack_config)
        today = datetime.date.today().isoformat()
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        # 如果当前时间范围是0点到0:29点，那么获取昨天的数据
        current_time = datetime.datetime.now().time()  # 获取当前时间的时间部分（时:分:秒）
        # 判断是否在00:00:00到00:29:59之间
        if datetime.time(0, 0) <= current_time < datetime.time(0, 30):
            data_date = yesterday  # 使用昨日数据
            title = "🎉 奇趣测测屋-昨日汇总数据 🎉"
        else:
            data_date = today  # 其他时间使用今日数据
            title = "🎉 奇趣测测屋-实时数据监控 🎉"

        # 获取实时数据
        quiz_start_count = db_donkey.get_total_event_count_by_date(data_date, 'quiz_start')
        quiz_ad_watched_count = db_donkey.get_total_event_count_by_date(data_date, 'quiz_ad_watched')
        top5_quizIds = db_donkey.get_top5_quizIds_by_date(data_date,'quiz_ad_watched')

        # 基本信息配置
        subtitle = f"时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        content = ("* 答题情况：* \n"
                   f"-- 总题目请求数： ` {quiz_start_count} `，答题流失数： ` {quiz_start_count - quiz_ad_watched_count} `\n"
                   f"-- 总完播广告数： ` {quiz_ad_watched_count} `\n"
                   "* 答题TOP5：*\n")
        i = 1
        for quizId_str, count in top5_quizIds:
            # 将字符串转换为JSON对象
            quizId_json = json.loads(quizId_str)
            content += f"-- TOP{i}： ` {quizId_json.get('quizId','未知')} `，完播广告数： ` {count} `\n"
            i += 1
        if i == 1:
            content += "-- 暂无排行数据\n"
        footer_text = "如果有任何问题，请联系支持团队。"
        footer_icon = ":information_source:"
        # 发送消息
        try:
            slack_helper.send_fancy_notification(slack_channel_id, title, content, subtitle, footer_text, footer_icon)
        except Exception as e:
            logger.error(f'发生异常: {str(e)}')