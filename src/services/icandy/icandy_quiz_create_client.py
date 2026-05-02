# -*- coding: utf-8 -*-
import json
import time

import requests

from src.api.llm_factory import get_llm_client
from src.config.config import config
from src.core.logger import logger
from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient
from src.utils.quiz_tools import shuffle_by_json, extract_json_from_text

# 顶层必需字段 / 结果项必需字段
_QUIZ_REQUIRED_FIELDS = ('quiz_no', 'title', 'description', 'questions', 'results')
_RESULT_REQUIRED_FIELDS = ('min_score', 'max_score', 'title', 'description')


class ICandyQuizCreatorClient:
    """趣味测验题目生成客户端：调用 LLM 生成 → 校验 → 入库 → 提交 API"""

    PROMPT_TEMPLATE = (
        '我有一些娱乐有趣的测试题目，主要面对人群为年轻人。请按我的要求生成一份完整的测试题，要求包含5道有趣且易裂变的问题（每题4个选项，对应不同分数）以及4个不同的测试结果。\n'
        '同时，为这个测验生成一张1:1尺寸的头像，提供符合年轻人审美的 Stable Diffusion 提示词（prompt 和 negative_prompt）。\n'
        '【输出格式要求（非常重要）】\n'
        '1. 必须且只能输出合法、纯粹的 JSON 格式字符串。\n'
        '2. 绝对不要包含任何 Markdown 代码块标记（如 ```json 和 ```），不要输出任何前言、后记或解释说明文字。\n'
        '3. 保证输出一定能被成功解析。所有字符串内容请处理好转义字符。\n'
        '4. JSON 结构必须严格参考下方示例，不得增加、减少或修改字段名。\n'
        '5. 除 image_prompt 中的内容（需全英文）外，其余字段内容均为中文。\n'
        '【参考示例】\n'
        '输入：quiz_no: quiz_079, title: 测测你是不是话题终结者\n'
        '期望输出严格一致的JSON结构（此处仅为格式参考）：\n'
        '{"quiz_no":"quiz_079","title":"测测你是不是话题终结者","description":"通过5道选择题，看看你是不是拥有让话题瞬间\\"凉凉\\"的神奇能力！",'
        '"questions":[{"id":0,"text":"家人聊起亲戚的八卦，你会？","options":[{"id":0,"text":"不耐烦地吼\'别聊这些没用的\'","score":4},'
        '{"id":1,"text":"心不在焉地\'嗯嗯\'两声","score":3},{"id":2,"text":"津津有味地参与八卦讨论","score":1},'
        '{"id":3,"text":"自顾自地讲自己今天的网购经历","score":2}]},{"id":1,"text":"网友在群里分享生活趣事，你会？",'
        '"options":[{"id":0,"text":"回复\'这也能算趣事？\'","score":4},{"id":1,"text":"跟着一起哈哈哈互动","score":1},'
        '{"id":2,"text":"发个\'[哈欠]\'表情后不再说话","score":3},{"id":3,"text":"发自己刚拍的美食照片","score":2}]},'
        '{"id":2,"text":"聚会时有人分享旅行经历，你会？","options":[{"id":0,"text":"简单回应\'不错啊\'后低头玩手机","score":3},'
        '{"id":1,"text":"分享自己的精彩旅行故事","score":1},{"id":2,"text":"说自己忙得根本没时间旅行","score":2},'
        '{"id":3,"text":"大声吐槽\'旅行有啥好的，累还花钱\'","score":4}]},{"id":3,"text":"同事在抱怨工作压力大，你会？",'
        '"options":[{"id":0,"text":"随口安慰\'加油挺住\'后开始刷手机","score":3},{"id":1,"text":"开始大倒苦水说自己压力更大","score":2},'
        '{"id":2,"text":"认真倾听并给出实用建议","score":1},{"id":3,"text":"翻个白眼说\'谁工作不难啊\'","score":4}]},'
        '{"id":4,"text":"朋友兴奋地和你分享新追的电视剧，你会？","options":[{"id":0,"text":"兴致勃勃和朋友一起讨论剧情走向","score":1},'
        '{"id":1,"text":"直接打断说\'就这？无聊透顶\'","score":4},{"id":2,"text":"眼睛都不抬地回\'哦\'","score":3},'
        '{"id":3,"text":"突然开始讲自己的宠物趣事","score":2}]}],'
        '"results":[{"min_score":13,"max_score":16,"title":"「话题冰封者」",'
        '"description":"你绝对是话题的\\"超级杀手\\"，只要你一开口，再热闹的话题都能瞬间被你冻住，变成一片死寂。以后聚会的时候，大家可能都得提前准备个\\"话题暖炉\\"咯！",'
        '"recommendation":"试着多给别人一些表达的空间，学会倾听，说不定能发现很多有意思的事儿呢！"},'
        '{"min_score":5,"max_score":8,"title":"「话题小天使」",'
        '"description":"哇塞！你就是社交场上的\\"话题救星\\"，总能让聊天的氛围轻松愉快，大家都喜欢围着你聊天，有在你地方就不会冷场，简直是社交界的\\"小太阳\\"！",'
        '"recommendation":"保持住你的热情和活力，继续在社交场上发光发热吧！"},'
        '{"min_score":17,"max_score":20,"title":"「话题黑洞」",'
        '"description":"你就像一个神秘的\\"话题黑洞\\"，任何话题靠近你都会被无情吞噬，消失得无影无踪。别人好不容易燃起的聊天热情，到你这儿就像掉进了无底洞，再也冒不出泡来。",'
        '"recommendation":"赶紧修炼一下自己的聊天技巧吧，不然以后可能要孤独地和空气聊天咯！"},'
        '{"min_score":9,"max_score":12,"title":"「话题小迷糊」",'
        '"description":"你有时候会不小心终结话题，可能是因为太着急表达自己，或者没太跟上别人的节奏。不过没关系，偶尔的小失误不影响你成为一个还不错的聊天伙伴啦！",'
        '"recommendation":"下次聊天的时候稍微放慢点节奏，多听听别人在说什么，这样就能更好地延续话题啦！"}],'
        '"image_prompt":{"prompt":"","negative_prompt":""}}\n'
        '参考结束，下面我要提供新的题目：\n'
    )

    MAX_RETRY = 1

    def __init__(self):
        self.llm_client = get_llm_client()
        self.db_client = ICandyQuizDBClient()

    # ------------------------------------------------------------------
    # 校验
    # ------------------------------------------------------------------

    @staticmethod
    def validate_quiz_json(data: dict) -> bool:
        """验证测验 JSON 结构有效性，校验失败则抛出 ValueError"""
        errors: list[str] = []

        for field in _QUIZ_REQUIRED_FIELDS:
            if field not in data:
                errors.append(f"缺少必要字段: {field}")

        questions = data.get('questions', [])
        if questions:
            if not (5 <= len(questions) <= 8):
                errors.append("题目数量需在5-8之间")
            for idx, q in enumerate(questions):
                for key in ('id', 'text', 'options'):
                    if key not in q:
                        errors.append(f"问题{idx}缺少{key}字段")
                options = q.get('options', [])
                if options and not (3 <= len(options) <= 5):
                    errors.append(f"问题{idx}的选项数量需在3-5之间")
                for oi, opt in enumerate(options):
                    for key in ('id', 'text', 'score'):
                        if key not in opt:
                            errors.append(f"问题{idx}选项{oi}缺少{key}字段")

        results = data.get('results', [])
        if results:
            if not (3 <= len(results) <= 5):
                errors.append("结果数量需在3-5之间")
            for idx, r in enumerate(results):
                for field in _RESULT_REQUIRED_FIELDS:
                    if field not in r:
                        errors.append(f"结果项{idx}缺少字段: {field}")

        if errors:
            raise ValueError("JSON校验失败: " + " ".join(errors))
        return True

    # ------------------------------------------------------------------
    # 生成
    # ------------------------------------------------------------------

    def process_quiz(self, quiz_info: dict):
        """
        处理单个测验题目：调用 LLM 生成 → JSON 解析 → 校验 → 入库。

        Returns:
            tuple: (quiz_json | None, raw_content, error_msg | None)
        """
        quiz_no = quiz_info.get('quiz_no', '')
        title = quiz_info.get('title', '')
        label = f"{quiz_no} {title}"

        logger.info(f"开始处理题目：{label}")

        if self.db_client.check_quiz_exist(quiz_no, title):
            logger.warning(f"已存在题目：{label}")
            return None, "", "已存在题目"

        total_tokens = 0
        prompt = self._build_prompt(quiz_info)

        for attempt in range(self.MAX_RETRY + 1):
            content_str, quiz_json, validation_error = "", None, None

            try:
                resp = self.llm_client.get_chat_response('user', prompt)
                
                # 兼容有可能返回None或空的时候
                content_str = resp.choices[0].message.content if resp and resp.choices and resp.choices[0].message else ""
                if resp and hasattr(resp, 'usage') and resp.usage:
                    total_tokens += resp.usage.total_tokens
            except Exception as e:
                validation_error = f"LLM 调用发生异常: {e}"
                logger.error(f"题目：{quiz_no} 第{attempt + 1}次调用失败，原因：{validation_error}")
                if attempt >= self.MAX_RETRY:
                    return None, "", validation_error
                time.sleep(1)
                continue

            if not content_str:
                validation_error = "LLM 接口返回内容为空"
                logger.warning(f"第{attempt + 1}次尝试失败，原因：{validation_error}")
                if attempt >= self.MAX_RETRY:
                    logger.error(f"题目：{quiz_no} 多次尝试均失败，最后错误：{validation_error}，共消耗token：{total_tokens}")
                    return None, content_str, validation_error
                time.sleep(1)
                continue

            # 现在可以安全地调用提取逻辑了
            quiz_json = extract_json_from_text(content_str)
            if quiz_json:
                try:
                    self.validate_quiz_json(quiz_json)
                except ValueError as e:
                    validation_error = str(e)
                    logger.warning(f"第{attempt + 1}次校验失败")

            if quiz_json and not validation_error:
                logger.info(f"题目：{quiz_no} 已生成内容，共消耗token：{total_tokens}")
                return shuffle_by_json(quiz_json), content_str, None

            error_type = "生成JSON失败" if not quiz_json else "校验失败"
            error_msg = validation_error or "无法生成有效JSON"
            last_error = f"{error_type}: {error_msg}"
            logger.warning(f"第{attempt + 1}次尝试失败，原因：{last_error}")

            if attempt >= self.MAX_RETRY:
                logger.error(f"题目：{quiz_no} 多次尝试均失败，最后错误：{last_error}，共消耗token：{total_tokens}")
                return None, content_str, last_error
            time.sleep(1)
            
        return None, "", "未知内部异常"

    # ------------------------------------------------------------------
    # 提交
    # ------------------------------------------------------------------

    def submit_quiz(self, quiz_info: dict, content_json) -> bool:
        """提交测验到 iCandy API"""
        quiz_no = quiz_info.get('quiz_no', '')
        title = quiz_info.get('title', '')
        label = f"{quiz_no} {title}"

        try:
            # 兼容有可能前缀是 http
            base_url = config.ICANDY_APP_URL.strip('/')
            api_url = f"{base_url}/open-api/ks-quiz/quiz/generate"

            response = requests.post(
                api_url,
                data=json.dumps(content_json, ensure_ascii=False).encode('utf-8'),
                headers={
                    "appId": config.ICANDY_APP_ID,
                    "appKey": config.ICANDY_APP_KEY,
                    "Content-Type": "application/json; charset=utf-8",
                },
                timeout=10,
            )
            response.raise_for_status()
            res = response.json()
            if res.get('code', -1) != 200 and res.get('code', -1) != 0:
                logger.error(
                    f"题目：{label} 接口调用失败: code={res.get('code')}, "
                    f"data={res.get('data', '未返回结果')}, msg={res.get('msg', '未返回结果')}"
                )
                return False
            logger.warning(f"成功提交测验: {label}，返回参数：{res}")
            return True
        except requests.exceptions.RequestException as e:
            logger.error(f"题目：{label} 接口调用失败: {e}")
            return False

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _build_prompt(self, quiz_info: dict) -> str:
        """构建生成提示语，支持 custom_prompt 覆盖"""
        if custom_prompt := quiz_info.get('custom_prompt'):
            return custom_prompt
        return f"{self.PROMPT_TEMPLATE} quiz_no : {quiz_info.get('quiz_no', '')},   title : {quiz_info.get('title', '')}"


    def upload_quiz_image(self, quiz_no: str, url: str) -> bool:
        """调用 API 接口更新测验的配图"""
        try:
            # 兼容有可能前缀是 http
            base_url = config.ICANDY_APP_URL.strip('/')
            api_url = f"{base_url}/open-api/ks-quiz/quiz/ks-platform/upload-img"
            
            payload = {
                "quizNo": quiz_no,
                "url": url
            }
            
            response = requests.post(
                api_url,
                data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                headers={
                    "appId": config.ICANDY_APP_ID,
                    "appKey": config.ICANDY_APP_KEY,
                    "Content-Type": "application/json; charset=utf-8",
                },
                timeout=10,
            )
            response.raise_for_status()
            res = response.json()
            if res.get('code', -1) != 200 and res.get('code', -1) != 0:
                err_msg = (f"更新测验 {quiz_no} 图片失败: code={res.get('code')}, "
                           f"data={res.get('data', '未返回结果')}, msg={res.get('msg', '未返回结果')}")
                logger.error(err_msg)
                raise ValueError(err_msg)
            logger.info(f"成功更新测验 {quiz_no} 图片: {url}")
            return True
        except requests.exceptions.RequestException as e:
            logger.error(f"更新测验 {quiz_no} 图片接口调用失败: {e}")
            raise e
