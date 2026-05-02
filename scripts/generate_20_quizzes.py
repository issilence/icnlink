#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 20 道新题目并提交到 API
"""
import os
import sys
import requests
from datetime import datetime, timedelta

# 添加项目根目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(PROJECT_ROOT, 'src', 'config', '.env')
load_dotenv(ENV_PATH)

from src.services.icandy.icandy_quiz_db_client import ICandyQuizDBClient
from src.database.db_client import DBClient

def get_popular_quizzes():
    """获取最近 7 天的热门题目"""
    client = ICandyQuizDBClient()
    db = DBClient(client.icandy_config)
    
    # 最近 7 天起始日期
    seven_days_ago = (datetime.now() - timedelta(days=7)).strftime('%Y-%m-%d')
    
    # 查询热门题目 TOP 20
    sql = """
        SELECT q.quiz_no, q.quiz_name, q.quiz_type, COUNT(*) as cnt 
        FROM ks_quiz_session s 
        JOIN ks_quiz q ON s.quiz_no = q.quiz_no 
        WHERE DATE(s.create_time) >= %s 
        GROUP BY q.quiz_no, q.quiz_name, q.quiz_type 
        ORDER BY cnt DESC 
        LIMIT 20
    """
    result = db.query_all(sql, (seven_days_ago,))
    print(f"📊 最近 7 天热门题目 TOP 20:")
    for row in result:
        print(f"  {row[0]}: {row[1]} (题型:{row[2]}, 答题数:{row[3]})")
    
    # 查询题型分布
    type_sql = """
        SELECT q.quiz_type, COUNT(*) as cnt 
        FROM ks_quiz_session s 
        JOIN ks_quiz q ON s.quiz_no = q.quiz_no 
        WHERE DATE(s.create_time) >= %s 
        GROUP BY q.quiz_type 
        ORDER BY cnt DESC
    """
    type_result = db.query_all(type_sql, (seven_days_ago,))
    print(f"\n📈 题型分布:")
    type_names = {0: '单选题', 1: '多选题', 2: '判断题', 3: '填空题', 4: '匹配题', 5: '综合题'}
    for row in type_result:
        print(f"  {type_names.get(row[0], '未知')}: {row[1]}")
    
    return result

def get_existing_quizzes():
    """获取现有题目避免重复"""
    client = ICandyQuizDBClient()
    db = DBClient(client.icandy_config)
    
    sql = "SELECT quiz_no, quiz_name FROM ks_quiz ORDER BY create_time DESC LIMIT 200"
    result = db.query_all(sql, ())
    existing_titles = {row[1] for row in result}
    print(f"\n📚 已有题目数量：{len(existing_titles)}")
    return existing_titles

def generate_quiz_titles(existing_titles):
    """生成 20 个新题目"""
    # 高热度命名规律
    templates = [
        "测测你的老六行为触发率？",
        "测测你的冷门历史通指数？",
        "测测你的职场摸鱼等级？",
        "测测你的二次元含梗量？",
        "测测你的社交牛杂症程度？",
        "测测你的隐藏款人格类型？",
        "测测你的熬夜冠军指数？",
        "测测你的互联网黑话等级？",
        "测测你的摸鱼段位有多高？",
        "测测你的社恐等级？",
        "你是热评区哪类刺客？",
        "你是哪种隐藏款人类？",
        "你是哪种深夜 emo 选手？",
        "你是哪种互联网嘴替？",
        "你是哪种打工魂？",
        "你是哪种干饭人？",
        "你是哪种拖延症患者？",
        "你是哪种内卷王者？",
        "你是哪种社畜类型？",
        "你是哪种追更狂魔？",
        "你的同事对你悄悄话？",
        "你的末日生存评级？",
        "你的摸鱼技巧有多野？",
        "你的社牛指数有多高？",
        "你的熬夜等级有多深？",
        "西游记你会是哪个徒弟？",
        "国漫里你的守护灵是谁？",
        "恋与深空你的男主是谁？",
        "你的职场人设是哪部剧？",
        "你的社交圈像哪部动漫？",
    ]
    
    # 过滤重复的
    new_titles = [t for t in templates if t not in existing_titles][:20]
    
    if len(new_titles) < 20:
        # 如果不够，添加更多变体
        extra_templates = [
            f"测测你的 XXX 指数？(第{i}弹)" for i in range(1, 10)
        ]
        for t in extra_templates:
            if t not in existing_titles and len(new_titles) < 20:
                new_titles.append(t)
    
    return new_titles

def submit_to_api(quiz_titles):
    """提交到 API 生成题目"""
    url = "http://192.168.123.77:15000/api/action"
    
    quiz_infos = [{"title": title} for title in quiz_titles]
    
    payload = {
        "action": "generate_quiz",
        "quiz_infos": quiz_infos
    }
    
    print(f"\n🚀 提交 {len(quiz_infos)} 道题目到 API...")
    print(f"API 地址：{url}")
    
    try:
        response = requests.post(url, json=payload, headers={"Content-Type": "application/json"})
        result = response.json()
        print(f"✅ 提交成功！")
        print(f"   返回结果：{result}")
        return result
    except Exception as e:
        print(f"❌ 提交失败：{e}")
        # 尝试备用服务器
        backup_url = "http://192.168.123.122:5001/api/action"
        print(f"   尝试备用服务器：{backup_url}")
        try:
            response = requests.post(backup_url, json=payload, headers={"Content-Type": "application/json"})
            result = response.json()
            print(f"✅ 备用服务器提交成功！")
            print(f"   返回结果：{result}")
            return result
        except Exception as e2:
            print(f"❌ 备用服务器也失败：{e2}")
            raise

def main():
    print("=" * 60)
    print("🎯 生成 20 道新题目")
    print("=" * 60)
    
    # 1. 获取热门题目
    popular = get_popular_quizzes()
    
    # 2. 获取现有题目
    existing = get_existing_quizzes()
    
    # 3. 生成新题目
    new_titles = generate_quiz_titles(existing)
    print(f"\n✨ 生成 {len(new_titles)} 道新题目:")
    for i, title in enumerate(new_titles, 1):
        print(f"  {i}. {title}")
    
    # 4. 提交到 API
    result = submit_to_api(new_titles)
    
    print("\n" + "=" * 60)
    print("✅ 完成！")
    print("=" * 60)

if __name__ == "__main__":
    main()
