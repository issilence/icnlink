from typing import Optional
from src.config.config import config
from src.core.llm_interface import LLMInterface
from src.api.openai_api import OpenAIAPI
from src.api.ark_api import ArkAPI


def get_llm_client(api_key: Optional[str] = None) -> LLMInterface:
    """根据配置获取 LLM 客户端实例。

    Args:
        api_key: 可选的 API 密钥。

    Returns:
        LLMInterface: 实现 LLMInterface 的客户端实例。
    
    Raises:
        ValueError: 如果配置了不支持的 LLM 提供商。
    """
    provider = config.LLM_PROVIDER.lower()

    if provider == 'openai':
        return OpenAIAPI(api_key=api_key)
    elif provider == 'ark':
        return ArkAPI(api_key=api_key)
    else:
        raise ValueError(f"不支持的 LLM 提供商: {provider}")
