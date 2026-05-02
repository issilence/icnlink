import json
import time
from datetime import datetime
from typing import List, Optional, Dict, Any, Union
from dataclasses import dataclass, field, asdict

@dataclass
class ResourceInfo:
    """
    资源信息类，对应 payload 中的 resourceInfos 列表项。
    """
    resourceLink: str = ""
    resourceCover: str = ""  # 资源封面路径
    resourceId: int = 0      # 资源ID
    resourcePath: str = ""   # 资源路径 (e.g., /pages/question/question?quizNo=...)
    resourceTitle: str = ""  # 资源标题
    uniqueId: int = 0        # 唯一ID
    aiSuggestion: str = '{"title":"","img":""}' # AI 建议配置
    status: int = 1          # 状态，默认为 1

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return asdict(self)


class PayloadBuilder:
    """
    Payload 构造器，用于生成快手任务发布的请求体 (payload.json)。
    支持灵活配置关键字段，其他字段使用默认值。
    """

    def __init__(
        self,
        # --- 可修改字段 ---
        mini_app_id: str,
        classifications: List[int],
        distribution_plan_title: str,
        effective_time: Optional[int] = None,
        lost_time: Optional[int] = None,
        # 资源相关 (二选一：可以直接传 resource_infos 列表，也可以传单个资源的详细字段)
        resource_infos: Optional[List[Dict[str, Any]]] = None,
        # 如果 resource_infos 为 None，则使用以下字段构造单个资源
        resource_cover: str = "",
        resource_id: int = 1,
        resource_path: str = "",
        resource_title: str = "",
        unique_id: int = 0,
    ):
        """
        初始化 PayloadBuilder。

        Args:
            mini_app_id (str): 小程序 ID
            classifications (List[int]): 分类 ID 列表
            distribution_plan_title (str): 分销计划标题
            effective_time (Optional[int]): 生效时间 (毫秒级时间戳)。如果不传，默认为当天 00:00:00。
            lost_time (Optional[int]): 失效时间 (毫秒级时间戳)。如果不传，默认为当天 5 年后的 00:00:00。
            resource_infos (Optional[List[Dict]]): 完整的资源信息列表。如果提供此参数，将忽略后面的单资源字段。
            resource_cover (str): 单个资源封面路径 (当 resource_infos 为空时有效)
            resource_id (int): 单个资源 ID (当 resource_infos 为空时有效)
            resource_path (str): 单个资源路径 (当 resource_infos 为空时有效)
            resource_title (str): 单个资源标题 (当 resource_infos 为空时有效)
            unique_id (int): 单个资源唯一 ID (当 resource_infos 为空时有效)
        """
        self.mini_app_id = mini_app_id
        self.classifications = classifications
        self.distribution_plan_title = distribution_plan_title

        # 处理时间默认值
        if effective_time is not None:
             self.effective_time = effective_time
        else:
             # 默认为今天 00:00:00
             now = datetime.now()
             today_zero = datetime(now.year, now.month, now.day)
             self.effective_time = int(today_zero.timestamp() * 1000)

        if lost_time is not None:
             self.lost_time = lost_time
        else:
             # 默认为当前时间后 5 年的同月同日 00:00:00
             now = datetime.now()
             try:
                 future_year = now.year + 5
                 future_date = datetime(future_year, now.month, now.day)
             except ValueError:
                 # 处理闰年 2月29日 -> 平年 2月28日
                 future_date = datetime(now.year + 5, 2, 28)
             self.lost_time = int(future_date.timestamp() * 1000)


        # 处理资源列表逻辑
        if resource_infos is not None:
            self.resource_infos = resource_infos
        else:
            # 构造单个资源
            single_resource = ResourceInfo(
                resourceCover=resource_cover,
                resourceId=resource_id,
                resourcePath=resource_path,
                resourceTitle=resource_title,
                uniqueId=unique_id
            )
            self.resource_infos = [single_resource.to_dict()]

    def build(self) -> Dict[str, Any]:
        """
        构建并返回完整的 payload 字典。
        """
        # 默认值配置 (基于提供的 payload.json)
        payload = {
            "resourceSource": 1,
            "miniAppId": self.mini_app_id,
            "indicators": [1],
            "bidType": 2,
            "distributionMatchType": 1,
            "payType": 3,
            "bidInfos": [{
                "bidValueType": 6,
                "bidValue": 7000,
                "bidCondition": {
                    "key": "none",
                    "op": "ge",
                    "value": 0
                }
            }],
            "budget": None,
            "classifications": self.classifications,
            "effectiveTime": self.effective_time,
            "lostTime": self.lost_time,
            "introduce": "建议：\n✅ 情景演绎：围绕测试结果设计搞笑/反转剧情\n✅ 测试过程展示：突出测试结果的神奇/精准/趣味性（例：\"测完我和闺蜜的CP值，她居然把我拉黑了？\"）\n✅ 热点结合：蹭影视剧/明星/节日热点（例：七夕专属\"桃花运测试\"）\n要求：\n⭐ 视频中需清晰展示与接单主题一致\n⭐ 视频必须积极向上，禁止出现低俗、违背公序良俗内容\n⭐ 不得有损品牌形象内容，保证视频原创，拒绝搬运、简陋拼接、虚假诈骗",
            "settleDesc": "1、结算方式：小程序内广告收入分成。\n2、分成比例：小程序内广告收入70%。\n3、说明：用户从达人视频内进入小程序进行观看广告，广告的曝光次数越高，则达人从该视频得到的广告收益就会越高。\n4、收益预估：用户从达人视频进入小程序后，累计观看1000次广告，预计可获得收益30-100元，实际收益以平台收益为准。",
            "agreement": {
                "title": "",
                "url": ""
            },
            "attendLimit": -1,
            "crowdInfo": {
                "type": 1,
                "channels": [],
                "userIds": [],
                "uploadFileName": ""
            },
            "minFansCount": -1,
            "maxFansCount": -1,
            "autoAppendSwitch": 0,
            "onceAppendAmount": 0,
            "appendAmountRatio": "",
            "appendAmountCeiling": 0,
            "resourceInfos": self.resource_infos,
            "distributionPlanTitle": self.distribution_plan_title,
            "subResourceType": 2,
            "miniAppResourceType": 1,
            "taskMountType": 1,
            "examples": ["https://v.kuaishou.com/qc7hAW"]
        }
        return payload

def create_resource_infos(base_resources: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """
    辅助函数：批量创建资源信息列表，自动生成 resourceId 和 uniqueId。

    Args:
        base_resources (List[Dict[str, str]]): 包含基础信息的字典列表。
            每个字典应包含:
            - resourceCover (str): 封面路径
            - resourcePath (str): 资源路径
            - resourceTitle (str): 标题

    Returns:
        List[Dict[str, Any]]: 符合 PayloadBuilder 要求的 resource_infos 列表。
        resourceId 从 1 开始整数递增。
        uniqueId 从 0 开始整数递增。
    """
    resource_infos = []
    for index, base in enumerate(base_resources):
        # resourceId 从 1 开始
        current_resource_id = index + 1
        # uniqueId 从 0 开始
        current_unique_id = index
        
        resource = ResourceInfo(
            resourceCover=base.get("resourceCover", ""),
            resourcePath=base.get("resourcePath", ""),
            resourceTitle=base.get("resourceTitle", ""),
            resourceId=current_resource_id,
            uniqueId=current_unique_id
        )
        resource_infos.append(resource.to_dict())
    return resource_infos