import openai
from typing import Any, Optional
from retry import retry
from src.config.config import config
from src.core.llm_interface import LLMInterface
from src.core.logger import logger


class OpenAIAPI(LLMInterface):
    """OpenAI API 客户端。"""

    def __init__(self, api_key: Optional[str] = None):
        """初始化 OpenAIAPI 客户端。

        Args:
            api_key: 可选的 API 密钥。如果未提供，使用 config.OPENAI_API_KEY。
        """
        self.client = openai.OpenAI(
            base_url=config.OPENAI_API_URL,
            api_key=api_key or config.OPENAI_API_KEY
        )

    @retry(
        exceptions=(
            openai.APIConnectionError,
            openai.APITimeoutError,
            openai.RateLimitError,
            openai.InternalServerError,
        ),
        tries=3,
        delay=1,
        backoff=2,
        logger=logger
    )
    def get_chat_response(self, role: str, prompt: str) -> Any:
        """获取聊天完成响应。

        Args:
            role: 消息发送者的角色（例如："user"、"system"）。
            prompt: 消息内容。

        Returns:
            聊天完成响应对象。
        """
        try:
            resp = self.client.chat.completions.create(
                model=config.OPENAI_CHAT_MODEL,
                messages=[
                    {"role": role, "content": prompt},
                ]
            )
            return resp
        except Exception as e:
            logger.error(f"OpenAI 调用异常: {e}")
            raise