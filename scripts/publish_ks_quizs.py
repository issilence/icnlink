import os
import re
import csv
import datetime
import requests
import time
import random

def create_ks_distribution_plan(cookies, submit_times=1, batch_size=30):
    script_dir = os.path.dirname(os.path.abspath(__file__))
    data_file = os.path.join(script_dir, "data", "quiz_list.txt")

    for i in range(submit_times):
        print(f"=== 开始第 {i+1} 次提交 ===")
        rows = []
        try:
            with open(data_file, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                fieldnames = reader.fieldnames
                for row in reader:
                    rows.append(row)
        except Exception as e:
            print(f"读取数据文件失败: {e}")
            break

        # 获取状态为 '0' 的数据
        eligible_rows = [row for row in rows if row.get('status') == '0']
        
        if len(eligible_rows) < batch_size:
            print(f"当前剩余未发布数据 ({len(eligible_rows)} 条) 不足 {batch_size} 条，直接跳过并结束提交。")
            break
            
        selected_rows = eligible_rows[:batch_size]
        
        resource_data = []
        for row in selected_rows:
            quiz_no = row.get('quiz_no', '')
            resource_cover = row.get('resourceCover', '')
            raw_title = row.get('title', '')
            
            # 只保留汉字、英文、数字
            cleaned_title = re.sub(r'[^\u4e00-\u9fa5a-zA-Z0-9]', '', raw_title)
            resource_path = f"/pages/question/question?quizNo={quiz_no}"
            
            resource_data.append({
                "resourceCover": resource_cover,
                "resourcePath": resource_path,
                "resourceTitle": cleaned_title
            })

        # 动态生成 distribution_plan_title
        timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        distribution_plan_title = f"趣测萌盒{timestamp}"

        url = "http://192.168.123.112:5001/api/action"
        headers = {
            "Content-Type": "application/json"
        }
        payload = {
            "action": "create_ks_distribution_plan",
            "mini_app_id": "ks711568741928249299",
            "classifications": [14, 3],
            "distribution_plan_title": distribution_plan_title,
            "resource_data": resource_data,
            # "cookies": cookies
        }

        try:
            response = requests.post(url, headers=headers, json=payload)
            response.raise_for_status()
            result = response.json()
            
            # 只有在请求成功后才更新数据文件中的 status
            selected_quiz_nos = {r.get('quiz_no') for r in selected_rows}
            for row in rows:
                if row.get('quiz_no') in selected_quiz_nos:
                    row['status'] = '1'
                
            with open(data_file, 'w', encoding='utf-8', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
                
            print(f"第 {i+1} 次成功处理并提交了 {len(selected_rows)} 条数据。结果: {result}")
        except requests.exceptions.RequestException as e:
            print(f"第 {i+1} 次提交请求发生错误: {e}")
            break

        # 如果不是最后一次提交，进行 5-10 秒的随机延迟
        if i < submit_times - 1:
            delay = random.randint(5, 10)
            print(f"等待 {delay} 秒后进行下一次提交...\n")
            time.sleep(delay)

if __name__ == "__main__":

    cookies = "weblogger_did=web_90278296704EEC9E; _did=web_422349453398C330; language=zh-CN; account_id=17641437; did=web_f909a08904bb05fe3b9b5f33b6c13c60; apdid=ff0dbcc9-a692-4ae0-8faf-0abee0202346a9d30b3c1b2c85a0abad3e722fd52353:1763994240:1; _ga_H896PJ54TF=GS2.1.s1763994240$o6$g0$t1763994240$j60$l0$h0; _ga=GA1.2.2005954081.1747357892; didv=1771124111736; kwfv1=PnGU+9+Y8008S+nH0U+0mjPf8fP08f+98f+nLlwnrIP9P9PeZU+/bj+ASSPePlG9QD+fbD+/ZF+fLh+eQ08eZFP/+f8f8080rE8/ZFwe+jGnP9Pe+Sw/rUw/LlGfLl+fpj+/qhP9+D+0Lh80+DG0Q0GfHM8/S0P9LIPBG9G9Hh+9QjPAQj+/WUPeL7weGIPAQjP9HIwePlPApS+eZh+9Hh8Z==; bUserId=1000011293948; userId=2340721627; ud=2340721627; kuaishou.creator.marketing_st=Ch1rdWFpc2hvdS5jcmVhdG9yLm1hcmtldGluZy5zdBKwAfDHQaz_bpp5D9-6qf_F7lLDwSFrMYOqiBULAeyQ_LtgTzDlZ9fWJv3nGDFbvBU7tI3r4B-qJvlerTsR5jtv271PhEPb3ZCxQVzfWSO68CVSVU7mskUR5Ww4DhrGxip96nXBs0O9yIulF-ubR3238DRv3-K8xY-iermVnispcm_5ekipB-7526F-6WdVvpFwBRXl4oy5kj58EzbWzwpGVQmCpwp3g-iO5jSMn572U2AnGhIBkggpRdUxXqCKloSlt7NrlEkiIKbJz7Yd0EN2VplaijPcEsrvunJK2C8LD8MqH9f5lE72KAUwAQ; kuaishou.creator.marketing_ph=a2cd758af1b0dc3d8ba9d18079df44e689a4"

    # 可以通过修改 submit_times 和 batch_size 自定义提交次数 N 和每次提交数量 M
    create_ks_distribution_plan(cookies, submit_times=1, batch_size=30)
