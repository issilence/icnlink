from src.api.lark_client import LarkClient
from src.config.config import config
from src.core.logger import logger

class LarkNotifier:
    """飞书/飞书通知助手类"""

    def __init__(self, redis_client=None):
        """
        初始化飞书通知器

        Args:
            redis_client: Redis客户端（可选），用于令牌管理
                          如果为None，会尝试使用全局客户端或在没有缓存的情况下继续
        """
        # 如果未提供redis客户端，尝试从应用上下文获取，或传入None
        # 在当前项目结构中，可能需要导入或依赖调用者传入
        # 现在允许为None，因为LarkClient会处理（缺失时会警告）
        self.client = LarkClient(redis_client=redis_client)
        self.default_chat_id = config.LARK_DEFAULT_CHAT_ID

    def notify(self, title: str, content: str, level: str = "info", chat_id: str = None) -> bool:
        """
        发送飞书交互式卡片通知到群聊

        Args:
            title: 通知标题
            content: 通知内容（支持部分 markdown 语法）
            level: 通知级别 ("info", "success", "error", "warning")
            chat_id: 目标群聊ID，如果为None则使用默认值

        Returns:
            bool: 是否发送成功
        """
        target_chat_id = chat_id or self.default_chat_id
        if not target_chat_id:
            logger.warning("未提供通知群聊ID")
            return False

        # 内容截断，确保精炼（最多 500 字符）
        max_length = 500
        if len(content) > max_length:
            content = content[:max_length] + "...\n(内容过长已截断，请查看日志了解详情)"

        # 映射颜色
        level_colors = {
            "success": "green",
            "error": "red",
            "warning": "orange",
            "info": "blue"
        }
        config_color = level_colors.get(level, "blue")
        
        current_time = self._get_current_time()
        
        # 构建交互式卡片 JSON
        card_data = {
            "config": {
                "wide_screen_mode": True
            },
            "header": {
                "template": config_color,
                "title": {
                    "content": title,
                    "tag": "plain_text"
                }
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "content": content,
                        "tag": "lark_md"
                    }
                },
                {
                    "tag": "hr"
                },
                {
                    "tag": "note",
                    "elements": [
                        {
                            "tag": "plain_text",
                            "content": f"⏰ {current_time} | 来源: iCandy Auto Tools"
                        }
                    ]
                }
            ]
        }

        try:
            return self.client.send_interactive_message(
                receive_id=target_chat_id,
                receive_id_type="chat_id",
                card_data=card_data
            )
        except Exception as e:
            logger.exception(f"发送飞书交互式卡片通知失败: {e}")
            return False

    def _get_current_time(self) -> str:
        """获取当前格式化的本地时间"""
        from datetime import datetime
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def notify_task_result(self, task_name: str, status: str, result: str = None, error: str = None, chat_id: str = None):
        """
        专门用于单个任务结果通知的便捷方法
        """
        # 结果精炼：如果包含换行符，只取第一行作为核心总结
        def format_summary(text):
            if not text: return ""
            # 如果是字典/列表，先转字符串
            if isinstance(text, (dict, list)):
                import json
                text = json.dumps(text, ensure_ascii=False)
            
            lines = str(text).strip().split('\n')
            first_line = lines[0]
            # 如果第一行太长（例如包含 base64 或 巨型 JSON），截断它
            if len(first_line) > 200:
                first_line = first_line[:200] + "..."
                
            if len(lines) > 1:
                return f"**摘要**: {first_line}\n(更多详情已省略)"
            return first_line

        if status == "success":
            title, level = f"任务成功: {task_name}", "success"
            content = format_summary(result) if result else "任务已顺利完成"
        elif status == "warning":
            title, level = f"任务警告: {task_name}", "warning"
            content = format_summary(result) if result else "任务完成，但存在异常"
        elif status == "info":
            title, level = f"任务进度: {task_name}", "info"
            content = format_summary(result) if result else "正在处理中..."
        else:
            title, level = f"任务失败: {task_name}", "error"
            # 错误信息精炼：取错误的第一行，并限制最大长度，确保无冗余日志
            short_error = format_summary(error)
            if not short_error:
                short_error = "具体原因请查看后台日志"
                
            content = f"❌ **失败原因**: {short_error}"

        return self.notify(title, content, level, chat_id)

    def notify_batch_summary(self, task_name: str, total_count: int, success_count: int, fail_count: int, 
                             errors: list = None, duplicate_count: int = 0, chat_id: str = None) -> bool:
        """
        发送批量任务汇总通知
        
        Args:
            task_name: 任务名称
            total_count: 总任务数
            success_count: 成功数
            fail_count: 失败数
            errors: 错误信息列表 (可选)
            chat_id: 目标群聊ID
        """
        title = f"批量任务汇总: {task_name}"
        level = "success" if fail_count == 0 else "warning"
        if success_count == 0 and total_count > 0:
            level = "error"
            
        content = (
            f"📊 **执行统计**\n"
            f"- 新增派发数: {total_count}\n"
            f"- 成功接纳: {success_count}\n"
            f"- 重复剔除: {duplicate_count}\n"
            f"- 生成失败: {fail_count}\n"
        )
        
        if errors and len(errors) > 0:
            content += "\n⚠️ **精要错误摘要**:\n"
            # 只展示前 3 个独立错误摘要
            unique_errors = []
            for e in errors:
                err_str = str(e).split('\n')[0].strip()
                if len(err_str) > 100: err_str = err_str[:100] + "..."
                if err_str and err_str not in unique_errors:
                    unique_errors.append(err_str)
                if len(unique_errors) >= 3:
                    break
            
            for i, err in enumerate(unique_errors, 1):
                content += f"{i}. {err}\n"
                
            if len(errors) > len(unique_errors):
                content += "...(余下错误已省略)\n"

        return self.notify(title, content, level, chat_id)