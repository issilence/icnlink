import csv
import os
import json

import random
import re
import shutil
import string
import time
from datetime import datetime
from PIL import Image

from src.config.config import config
from src.core.logger import logger

def shuffle_options(options):
    """随机打乱选项顺序"""
    # 提取选项的 text 和 score，并保持 a、b、c、d 的顺序不变
    option_texts = [option['text'] for option in options]
    option_scores = [option['score'] for option in options]
    
    # 将 text 和 score 组合成列表，并随机打乱
    combined = list(zip(option_texts, option_scores))
    random.shuffle(combined)
    
    # 解压打乱后的列表，得到新的 text 和 score 列表
    shuffled_texts, shuffled_scores = zip(*combined)
    
    # 重新构建 options 列表，保持 a、b、c、d 的顺序不变
    shuffled_options = []
    for i in range(len(options)):
        shuffled_options.append({
            'id': options[i]['id'],
            'text': shuffled_texts[i],
            'score': shuffled_scores[i]
        })
    
    return shuffled_options

def shuffle_by_json(data):
    """验证并执行打乱json"""
    # 校验 data 是否为 JSON 解析后的字典类型（顶层为对象的情况）
    if not isinstance(data, dict):
        raise TypeError("data 必须是 JSON 解析后的字典类型（顶层为 JSON 对象）")

    # 对每个问题的 options 进行随机打乱
    for question in data['questions']:
        question['options'] = shuffle_options(question['options'])
    return data


def shuffle_by_folder(input_folder, output_folder):
    """打乱json文件中的选项"""
    # 确保输出文件夹存在
    os.makedirs(output_folder, exist_ok=True)

    # 遍历输入文件夹中的所有文件
    for filename in os.listdir(input_folder):
        if filename.endswith('.json'):
            input_path = os.path.join(input_folder, filename)
            output_path = os.path.join(output_folder, filename)

            try:
                # 读取 JSON 文件
                with open(input_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)

                # 对每个问题的 options 进行随机打乱
                for question in data['questions']:
                    question['options'] = shuffle_options(question['options'])

                # 将处理后的数据写入输出文件
                with open(output_path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)

                print(f'成功处理文件: {filename}')

            except json.JSONDecodeError as e:
                print(f'解析 JSON 文件时出错: {filename}, 错误信息: {e}')
            except KeyError as e:
                print(f'文件格式错误: {filename}, 缺少关键字段: {e}')
            except Exception as e:
                print(f'处理文件时出错: {filename}, 错误信息: {e}')


def get_quiz_infos_by_csv(file_path):
    """从csv中获取题目信息"""
    quiz_infos = []
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            csv_reader = csv.DictReader(f)
            # 检查 CSV 是否包含必需的标题字段
            required_fields = {'quiz_no', 'title', 'quiz_type'}

            if not required_fields.issubset(csv_reader.fieldnames):
                missing = required_fields - set(csv_reader.fieldnames)
                logger.error(f"CSV 文件 {file_path} 缺少必需字段: {missing}")
                return []  # 缺少必要字段时直接返回空列表

            for row_num, row in enumerate(csv_reader, start=2):  # 行号从2开始（首行是标题）
                try:
                    quiz_no = row['quiz_no']
                    title = row['title']
                    quiz_type = row['quiz_type']
                    # 检查字段是否为空
                    if not all([quiz_no, title, quiz_type]):
                        logger.warning(f"CSV 文件 {file_path} 第 {row_num} 行字段为空，已跳过")
                        continue
                    # quiz_type 字段存储
                    quiz_infos.append({'quiz_no': quiz_no, 'title': title, 'quiz_type': quiz_type})
                except KeyError as e:
                    logger.error(f"CSV 文件 {file_path} 第 {row_num} 行缺失字段: {e}，已跳过该行")
                except Exception as e:
                    logger.error(f"CSV 文件 {file_path} 第 {row_num} 行处理异常: {str(e)}，已跳过该行")
    except FileNotFoundError:
        logger.error(f"CSV 文件未找到: {file_path}")
    except PermissionError:
        logger.error(f"无权限访问 CSV 文件: {file_path}")
    except Exception as e:
        logger.error(f"读取 CSV 文件 {file_path} 时发生未知错误: {str(e)}")

    return quiz_infos


def extract_json_from_text(text):
    """从任意文本中提取有效的JSON对象（处理前后干扰内容）"""
    # 1. 先通过正则缩小范围（找最外层大括号）
    match = re.search(r'\{.*\}', text, re.DOTALL)  # 匹配包含至少一个{}的连续块
    if not match:
        return None

    # 2. 逐层验证JSON有效性（避免截断或多余内容）
    json_candidate = match.group()
    try:
        # 尝试直接解析（如果正则匹配的刚好是完整JSON）
        return json.loads(json_candidate)
    except json.JSONDecodeError:
        # 如果正则匹配的内容包含多余字符，尝试截断末尾无效部分
        for end in range(len(json_candidate), 0, -1):
            try:
                valid_json = json_candidate[:end]
                return json.loads(valid_json)
            except json.JSONDecodeError:
                continue
    return None


# 支持的图片格式扩展名
SUPPORTED_EXT = {'.jpg', '.jpeg', '.png', '.bmp', '.gif', '.tiff', '.webp'}

def process_folder(input_folder, output_dir):
    """裁剪整个图片文件夹"""
    # 创建输出目录
    os.makedirs(output_dir, exist_ok=True)

    # 遍历文件夹
    for filename in os.listdir(input_folder):
        file_path = os.path.join(input_folder, filename)

        # 跳过子目录和非文件项
        if not os.path.isfile(file_path):
            continue

        # 检查文件扩展名
        ext = os.path.splitext(filename)[1].lower()
        if ext not in SUPPORTED_EXT:
            logger.warning(f"跳过不支持的文件：{filename}")
            continue

        # 处理单个图片
        split_image(file_path, output_dir)


def split_image(image_path, output_dir):
    """分割单个图片"""
    # 确保输出目录存在
    os.makedirs(output_dir, exist_ok=True)
    try:
        img = Image.open(image_path)
    except Exception as e:
        logger.error(f"无法打开 {os.path.basename(image_path)}: {str(e)}")
        return

    width, height = img.size
    mid_x = width // 2
    mid_y = height // 2

    # 定义四个分区的坐标
    regions = [
        (0, 0, mid_x, mid_y),  # 左上
        (mid_x, 0, width, mid_y),  # 右上
        (0, mid_y, mid_x, height),  # 左下
        (mid_x, mid_y, width, height)  # 右下
    ]

    # 处理文件名
    base_name = os.path.basename(image_path)
    name, ext = os.path.splitext(base_name)

    # 分割并保存
    for i, box in enumerate(regions, 1):
        try:
            cropped = img.crop(box)
            output_path = os.path.join(output_dir, f"{name}_part{i}{ext}")
            cropped.save(output_path)
            logger.info(f"生成：{output_path}")
        except Exception as e:
            logger.error(f"保存 {base_name} 分区 {i} 失败：{str(e)}")


def compress_png_to_target(input_folder, output_folder, quality_tolerance=0.2):
    """
    压缩指定文件夹内所有PNG图片至约原大小的20%
    自动处理透明背景(转为白色)并保存为JPEG格式
    """
    if not os.path.exists(output_folder):
        os.makedirs(output_folder)

    for filename in os.listdir(input_folder):
        if not filename.lower().endswith('.png'):
            continue

        input_path = os.path.join(input_folder, filename)
        output_name = os.path.splitext(filename)[0] + '.jpg'
        output_path = os.path.join(output_folder, output_name)

        with Image.open(input_path) as img:
            if img.mode in ('RGBA', 'P'):
                background = Image.new('RGB', img.size, (255, 255, 255))
                background.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
                img = background
            else:
                img = img.convert('RGB')

            original_size = os.path.getsize(input_path)
            target_size = original_size * quality_tolerance

            # 调整初始质量范围，提高下限
            low, high = 65, 95
            best_quality = 85
            # 增加迭代次数，提高查找精度
            for _ in range(20):
                mid = (low + high) // 2
                img.save(output_path, quality=mid, optimize=True)
                current_size = os.path.getsize(output_path)

                if current_size < target_size:
                    high = mid - 1
                    best_quality = mid
                else:
                    low = mid + 1

                # 缩小误差范围，提高质量精度
                if abs(current_size - target_size) < target_size * 0.02:
                    break

            img.save(output_path, quality=best_quality, optimize=True)
            logger.info(f"压缩完成: {filename} -> {output_name} [质量:{best_quality}]")
            print(f"压缩完成: {filename} -> {output_name} [质量:{best_quality}]")


# 裁剪并压缩图片
def crop_and_compress_image(input_path, output_folder, quality_tolerance=0.2):
    """裁剪并压缩图片"""
    # 判断output_folder最后是否有/，如果没有则加上
    if not output_folder.endswith('/'):
        output_folder += '/'

    # 生成随机唯一的文件夹名
    timestamp = time.strftime("%m%d%H%M")
    random_str = ''.join(random.choices(string.ascii_lowercase + string.digits, k=4))
    # 生成临时文件夹和结果文件夹名
    temp_folder_name = f"temp_images_{timestamp}{random_str}"
    result_folder_name = f"result_images"
    temp_folder = output_folder + temp_folder_name  # 临时图像位置
    result_folder = output_folder + result_folder_name  # 结果图像位置
    # 处理图片，裁剪四宫格图片
    split_image(input_path, temp_folder)
    # 压缩图片质量
    compress_png_to_target(temp_folder, result_folder, quality_tolerance)
    # 删除input_path，删除temp_folder，先清理目录内所有文件
    if os.path.isfile(input_path):
        try:
            os.remove(input_path)  # 删除文件用os.remove()
            logger.info(f"成功删除输入文件: {input_path}")
        except Exception as e:
            logger.error(f"删除输入文件失败: {input_path}, 错误: {e}")
    elif os.path.isdir(input_path):
        logger.warning(f"意外目录路径: {input_path}")

    for folder in [temp_folder]:
        try:
            if os.path.exists(folder):  # 检查目录是否存在
                shutil.rmtree(folder)  # 递归删除目录及内部所有文件/子目录
                logger.info(f"成功删除目录: {folder}")
            else:
                logger.info(f"目录不存在，无需删除: {folder}")
        except Exception as e:
            logger.error(f"删除目录失败: {folder}, 错误: {e}")

    # 返回结果文件夹名
    return result_folder


def process_and_upload_images(__output_folder, __quiz_infos, __oss_client, __db_quiz=None):
    """处理图片并重命名上传OSS，更新数据库"""
    logger.info("开始处理并上传图片...")
    for quiz_info in __quiz_infos:
        process_and_upload_image(__output_folder, quiz_info, __oss_client, __db_quiz)


def process_and_upload_image(__result_folder, __quiz_info, __oss_client, __db_quiz=None):
    """处理图片并重命名上传OSS，更新数据库"""
    logger.info("开始处理并上传图片...")
    # 获取所有题目信息并过滤已存在OSS图片的题目
    quiz_no = __quiz_info.get('quiz_no', '')
    quiz_title = __quiz_info.get('title', '')

    random_num = random.randint(1, 4)  # 生成1-4的随机整数
    image_path = __result_folder / f"{quiz_no}_part{random_num}.jpg"

    start_time = time.time()
    if image_path.exists() and image_path.stat().st_size < 300 * 1024:
        new_filename = f"{quiz_no}.jpg"
        new_image_path = __result_folder / new_filename

        # 重命名文件
        image_path.rename(new_image_path)
        logger.info(
            f"图片大小：{new_image_path.stat().st_size / 1024:.2f}Kb, 重命名: {image_path} -> {new_image_path}")

        # 上传到OSS
        __oss_client.upload_file(
            local_file_path=str(new_image_path),
            oss_target_path=f"image/{new_filename}"
        )
    else:
        logger.error(f"题目：{quiz_no}，图片不存在或大小不符合要求: {image_path}")