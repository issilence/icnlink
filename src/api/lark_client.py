import json
import requests
import lark_oapi as lark
from lark_oapi.api.im.v1 import *
from typing import Optional, Dict, Any

from src.core.logger import logger
from src.config.config import config


class LarkTokenManager:
    """管理飞书租户访问令牌"""
    
    def __init__(self, redis_client):
        self.redis_client = redis_client
        self.token_key = "icandy_tasks:lark_tenant_access_token"
        self.url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"

    def get_token(self, app_id: str, app_secret: str) -> Optional[str]:
        """获取并缓存飞书租户访问令牌(内部应用)"""
        try:
            if self.redis_client:
                cached_token = self.redis_client.get(self.token_key)
                if cached_token:
                     return cached_token.decode('utf-8') if isinstance(cached_token, bytes) else cached_token

            headers = {
                "Content-Type": "application/json; charset=utf-8"
            }
            payload = {
                "app_id": app_id,
                "app_secret": app_secret
            }
            
            response = requests.post(self.url, headers=headers, json=payload, timeout=10)
            response.raise_for_status()
            data = response.json()
            
            if data.get("code") == 0:
                tenant_access_token = data.get("tenant_access_token")
                expire = data.get("expire", 7200)
                # 为安全起见,缓存时间略少于过期时间
                if self.redis_client:
                    self.redis_client.setex(self.token_key, expire - 60, tenant_access_token)
                return tenant_access_token
            else:
                logger.error(f"获取租户访问令牌失败: {data.get('code')}, {data.get('msg')}")
                return None
                
        except Exception as e:
            logger.error(f"令牌获取失败: {e}")
            return None


class LarkClient:
    """飞书/Lark交互的通用客户端"""
    
    def __init__(self, redis_client=None):
        self.config = config
        self.app_id = self.config.LARK_APP_ID
        self.app_secret = self.config.LARK_APP_SECRET
        
        # 初始化飞书SDK客户端
        self.client = lark.Client.builder() \
            .app_id(self.app_id) \
            .app_secret(self.app_secret) \
            .log_level(lark.LogLevel.INFO) \
            .build()
            
        self.redis_client = redis_client
        self.token_manager = LarkTokenManager(self.redis_client) if redis_client else None

    def get_token(self) -> Optional[str]:
        """获取有效令牌"""
        if not self.token_manager:
            logger.warning("未提供Redis客户端,如需要则无法手动管理令牌")
            return None
            
        token = self.token_manager.get_token(self.app_id, self.app_secret)
        if token:
            logger.debug(f"获取到有效的飞书令牌: {token[:10]}...")
        return token

    def send_message(self, receive_id: str, receive_id_type: str, msg_type: str, content: Dict[str, Any]) -> bool:
        """通过飞书SDK发送消息
        
        Args:
            receive_id: 接收者ID (open_id, user_id, email, chat_id等)
            receive_id_type: ID类型 (open_id, user_id, email, chat_id)
            msg_type: 消息类型 (text, post, image, interactive等)
            content: 内容字典(将被转换为JSON字符串)
            
        Returns:
            bool: 成功返回True,否则返回False
        """
        try:
            # 构建请求
            request = CreateMessageRequest.builder() \
                .receive_id_type(receive_id_type) \
                .request_body(CreateMessageRequestBody.builder()
                              .receive_id(receive_id)
                              .msg_type(msg_type)
                              .content(json.dumps(content, ensure_ascii=False))
                              .build()) \
                .build()

            response = self.client.im.v1.message.create(request)

            if not response.success():
                logger.error(
                    f"飞书消息发送失败 | 类型: {msg_type}, 代码: {response.code}, 消息: {response.msg}, "
                    f"日志ID: {response.get_log_id()}"
                )
                return False

            logger.info(f"飞书消息发送成功 | ID: {response.data.message_id}")
            return True
            
        except Exception as e:
            logger.exception(f"发送飞书消息时发生异常: {e}")
            return False

    def send_text_message(self, receive_id: str, receive_id_type: str, text: str) -> bool:
        """发送文本消息的辅助方法"""
        content = {"text": text}
        return self.send_message(receive_id, receive_id_type, "text", content)

    def send_interactive_message(self, receive_id: str, receive_id_type: str, card_data: Dict[str, Any]) -> bool:
        """发送交互式卡片消息的辅助方法"""
        return self.send_message(receive_id, receive_id_type, "interactive", card_data)

    def send_post_message(self, receive_id: str, receive_id_type: str, title: str, content_list: list) -> bool:
        """发送富文本消息的辅助方法"""
        content = {
            "post": {
                "zh_cn": {
                    "title": title,
                    "content": content_list
                }
            }
        }
        return self.send_message(receive_id, receive_id_type, "post", content)
