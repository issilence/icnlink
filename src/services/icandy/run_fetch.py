import json
import requests
from typing import Dict, Any, Optional
from src.core.logger import logger
from src.services.icandy.payload_builder import PayloadBuilder, create_resource_infos


def create_distribution_plan(payload: Dict[str, Any], cookies: str) -> Optional[Dict[str, Any]]:
    """创建分销计划
    
    Args:
        payload: 请求体数据
        cookies: 认证cookie
        
    Returns:
        成功返回响应数据，失败返回None
    """
    url = "https://daren.kuaishou.com/rest/pc/creator/marketing/distribution/create"
    
    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Connection": "keep-alive",
        "Content-Type": "application/json",
        "Cookie": cookies,
        "Host": "daren.kuaishou.com",
        "Origin": "https://daren.kuaishou.com",
        "Referer": "https://daren.kuaishou.com/distribution-plan-create/recreate/117740",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36",
        "ktrace-str": "3|My43MDc5ODI3NzQ1NzU3MDg4LjI5OTQ2NDcyLjE3NzA0NzM2NDM0MzYuMTI1MQ==|My43MDc5ODI3NzQ1NzU3MDg4Ljc0MjE2NzUyLjE3NzA0NzM2NDM0MzYuMTI1MA==|0|webservice-ke-fe-heimdallr-platform-kfx|webservice|true|src:Js,seqn:841,rsi:ba5c8e17-325b-4489-9bdd-bf9548986c68,path:/distribution-plan-create/recreate/117740,rpi:b5588244b4",
        "sec-ch-ua": '"Not(A:Brand";v="8", "Chromium";v="144"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"'
    }
    
    logger.info(f"创建分销计划请求: url={url}, payload_size={len(json.dumps(payload, ensure_ascii=False))} chars")
    logger.debug(f"请求头: {headers}")
    logger.debug(f"请求体: {json.dumps(payload, ensure_ascii=False, indent=2)}")
    
    try:
        response = requests.post(url, headers=headers, json=payload, timeout=30)
        response.raise_for_status()
        
        result = response.json()
        logger.info(f"响应状态码: {response.status_code}, 响应体: {result}")
        
        if result.get("result") == 1 and result.get("data", {}).get("status") == 1:
            plan_id = result['data']['distributionPlanId']
            logger.success(f"分销计划创建成功: plan_id={plan_id}, message={result.get('message', '成功')}")
            return result
        else:
            error_msg = result.get('message', f'未知错误')
            error_data = result.get('data', {})
            logger.error(f"分销计划创建失败: result={result.get('result')}, message={error_msg}, data={error_data}")
            # 返回详细的错误信息，便于上层处理
            return {"error": error_msg, "data": error_data, "raw_result": result}
            
    except requests.exceptions.HTTPError as e:
        logger.error(f"HTTP错误: {e}, status_code={response.status_code}")
        if response.status_code == 400:
            logger.error("400错误: 请求参数错误，请检查Cookie、mini_app_id、资源路径、分类ID等参数")
        elif response.status_code == 401:
            logger.error("401错误: Cookie可能已过期，请重新获取有效的Cookie")
        elif response.status_code == 403:
            logger.error("403错误: 权限不足，请检查账号权限")
        
        try:
            error_content = response.text
            logger.error(f"HTTP {response.status_code} 错误响应内容: {error_content}")
        except:
            pass
        return None
        
    except requests.exceptions.RequestException as e:
        error_msg = f"网络请求失败: {e}"
        logger.error(error_msg)
        return {"error": error_msg, "type": "network_error"}
    except json.JSONDecodeError as e:
        error_msg = f"响应解析失败: {e}"
        logger.error(f"{error_msg}, 原始响应: {response.text if 'response' in locals() else 'N/A'}")
        return {"error": error_msg, "type": "parse_error", "raw_response": response.text if 'response' in locals() else None}
    except Exception as e:
        error_msg = f"创建分销计划异常: {e}"
        logger.error(error_msg)
        return {"error": error_msg, "type": "unknown_error"}


# def main():
#     """创建分销计划示例"""
    
#     cookies = "_did=web_8116914100976F27; did=web_58a018e24430c78f35397306e010567b1955; bUserId=1000011293948; userId=2340721627; account_id=17641437; ud=2340721627; kuaishou.creator.marketing_st=Ch1rdWFpc2hvdS5jcmVhdG9yLm1hcmtldGluZy5zdBLAARMdBm0r0tT0ZbrqBS9wXw3YnynE361yMrt-GW2BD2DaAdo8xuEb5glT0zL_q5vwZr_D3OUYzT8hKekpE2HudJwicJvwZb-LYHi4-14JCCS6eWW7Ow7EiACDbD-jhR_UmPxbQqT8ASwG_MP0aqghHFFBgLd3j8Xspov4VxCE37D6sGcv6sBD-juQqM9ZP45QIu_Z71RCT0-qDQ-4sDZEliHAq1Vh-xdvwFwjYC7zBLbKM1ykeJNOhKRP8NRGZmey3xoSllRgB9b80B6_wAafaBjoqqScIiCAsuje5tMmID4klKWia7oBcdu_nMqvveo2yvpVxCcHiigFMAE; kuaishou.creator.marketing_ph=d3af4c1f8658462746a5b6a4ac494e248edd"

#     resource_data = [
#         {
#             "resourceCover": "http://p5-plat.wskwai.com/kos/nlav11770/roUblBzP_20260207_.jpg",
#             "resourcePath": "/pages/question/question?quizNo=quiz_2756",
#             "resourceTitle": "你的充电方式是"
#         },
#         {
#             "resourceCover": "http://p5-plat.wskwai.com/kos/nlav11770/FlilwTph_20260207_.jpg",
#             "resourcePath": "/pages/question/question?quizNo=quiz_2757",
#             "resourceTitle": "测你的败家领域"
#         },
#         {
#             "resourceCover": "http://p5-plat.wskwai.com/kos/nlav11770/jFlkAfBe_20260207_.jpg",
#             "resourcePath": "/pages/question/question?quizNo=quiz_2759",
#             "resourceTitle": "你的梦境导演是"
#         }
#     ]


#     try:
#         # 使用工具函数自动生成带ID的资源列表
#         formatted_resources = create_resource_infos(resource_data)

#         builder = PayloadBuilder(
#             mini_app_id="ks711568741928249299",
#             classifications=[14, 3],
#             distribution_plan_title="趣测萌盒20260208",
#             resource_infos=formatted_resources
#         )
        
#         payload = builder.build()
#         result = create_distribution_plan(payload, cookies)
        
#         if result:
#             logger.info(f"分销计划创建完成: {json.dumps(result, ensure_ascii=False)}")
#         else:
#             logger.error("分销计划创建失败")
            
#     except Exception as e:
#         logger.error(f"执行main函数异常: {e}")


# if __name__ == "__main__":
#     main()