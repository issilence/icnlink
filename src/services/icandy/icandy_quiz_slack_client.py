import datetime

from src.config.config import config
from src.core.logger import logger
from src.api.slack_client import SlackHelper
from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient


class ICandyQuizSlackClient:
    def __init__(self):
        self.slack_config = {
           'slack_post_url': config.SLACK_POST_URL,
           'slack_app_token': config.SLACK_APP_TOKEN,
           'slack_bot_token': config.SLACK_BOT_TOKEN,
           'slack_bot_id': config.SLACK_BOT_ID,
          'slack_channel_id': config.SLACK_CHANNEL_ID,
          'slack_allowed_channels': config.SLACK_ALLOWED_CHANNELS,
        }

    def send_notice_by_realtime_data(self, slack_channel_id):
        db_ts = ICandyQuizDBClient()
        slack_helper = SlackHelper(self.slack_config)
        today = datetime.date.today().isoformat()
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        # 如果当前时间范围是0点到0:29点，那么获取昨天的数据
        current_time = datetime.datetime.now().time()  # 获取当前时间的时间部分（时:分:秒）
        # 判断是否在00:00:00到00:29:59之间
        if datetime.time(0, 0) <= current_time < datetime.time(0, 30):
            data_date = yesterday  # 使用昨日数据
            title = "🎉 趣测萌盒-昨日汇总数据 🎉"
        else:
            data_date = today  # 其他时间使用今日数据
            title = "🎉 趣测萌盒-实时数据监控 🎉"

        # 获取数据
        total_quiz_start_count = db_ts.get_quiz_total_count_by_date(data_date)
        quiz_ad_watched_count = db_ts.get_status_count_by_date(2, data_date)
        top5_quiznos = db_ts.get_top5_quiznos_by_date(2, data_date)

        # 基本信息配置
        subtitle = f"时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        content = ("* 答题情况：* \n"
                   f"-- 总请求数： ` {total_quiz_start_count} `\n"
                   f"-- 总完播数： ` {quiz_ad_watched_count} `\n"
                   f"-- 总完播率： ` {(quiz_ad_watched_count / total_quiz_start_count)*100:.2f}% `\n"
                   f" * 答题TOP5：*\n"
                   "| 排名 |  题目ID  | 请求数 | 完播数 |\n")
        i = 1
        for quizno, count in top5_quiznos:
            quizno_start_count = db_ts.get_quiz_total_session_count(quizno, data_date)
            content += f"| `{i:2}` | `{quizno:6}` | `{quizno_start_count:5}` | `{count:5}` |\n"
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