# -*- coding: utf-8 -*-

from src.api.llm_factory import get_llm_client
from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient


class ICandyCreateImageClient(object):
    def __init__(self):
        self.llm_client = get_llm_client()
        self.db_client = ICandyQuizDBClient()
        self.icandy_image_prompt_base = '''你是一位精通 Stable Diffusion 的 AI 绘画专家。你的任务是将给出的“题目内容”转化为一串高质量、充满细节的 AI 绘画提示词（Prompt）。
                                        请严格遵守以下规范：
                                        1. **输出内容**：仅输出 Prompt 文本，不要有任何解释、引导词、开场白或结束语。不要使用 Markdown 格式（如 ``` ）。
                                        2. **结构规范**：Prompt 应包含：核心主体、环境背景、光影氛围、艺术风格、画质增强（如 masterpiece, best quality, highly detailed）。
                                        3. **风格亮度**：如涉及到黑暗系的题目内容，应避免出现暗黑、暴力、血腥等场景。
                                        4. **语言要求**：使用英语单词或短语，用英文逗号分隔。
                                        5. **权重表达**：使用括号表达权重，如 (item:1.5) 表示高度强调。
                                        6. **禁令**：避免自然语言描述。

                                        示例：
                                        题目内容：一只在樱花树下的小猫。
                                        输出：masterpiece, best quality, (1cat:1.2), cute, fluffy, sitting under cherry blossom trees, (falling petals:1.1), soft sunlight, spring atmosphere, highly detailed, macro lens, 8k.
                                        '''

    def generate_prompt(self, quiz_no):
        """为没有提示词的题目生成提示词"""
        from src.core.logger import logger
        logger.info(f"开始为题目 {quiz_no} 生成提示词...")
        quiz = self.db_client.get_quiz_by_no(quiz_no)
        if not quiz:
            logger.error(f"在 ks_quiz 中未找到题目 {quiz_no}")
            return None, None
            
        logger.info(f"寻找到题目: {quiz.get('quiz_name')}")
        quiz_name = quiz.get("quiz_name", "")
        prompt_text = f"{self.icandy_image_prompt_base}\n请根据以下内容生成：\n题目内容：{quiz_name}\n仅输出生成的 Prompt："
        
        try:
            # 使用 LLM 生成
            logger.info(f"开始调用 LLM 接口，Prompt长度: {len(prompt_text)}")
            response = self.llm_client.get_chat_response('user',prompt_text)
            if not response or not response.choices:
                logger.error(f"LLM 接口返回为空: {response}")
                return None, None

            # 这里简单处理，假设 LLM 直接输出 prompt
            generated_prompt = response.choices[0].message.content.strip()
            logger.info(f"LLM 生成成功，Prompt内容: {generated_prompt[:50]}...")
            negative_prompt = "nsfw, lowres, bad anatomy, bad hands, text, error, missing fingers, extra digit, fewer digits, cropped, worst quality, low quality, normal quality, jpeg artifacts, signature, watermark, username, blurry, dark atmosphere"
            
            # 保存到数据库
            # self.db_client.save_quiz_prompt(quiz_no, generated_prompt, negative_prompt)
            return generated_prompt, negative_prompt
        except Exception as e:
            logger.error(f"生成提示词失败 (LLM 调用或处理中发生异常): {e}")
            import traceback
            logger.error(traceback.format_exc())
            return None, None