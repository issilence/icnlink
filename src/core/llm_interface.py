from abc import ABC, abstractmethod
from typing import Any

class LLMInterface(ABC):
    """LLM 接口基类，定义所有 LLM 提供商必须实现的方法。"""

    @abstractmethod
    def get_chat_response(self, role: str, prompt: str) -> Any:
        """获取聊天完成响应。

        Args:
            role: 消息发送者的角色（例如："user"、"system"）。
            prompt: 消息内容。

        Returns:
            聊天完成响应对象。
        """
        pass
