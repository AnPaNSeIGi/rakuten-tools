#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CSV合并工具
功能：
- 将指定目录下所有匹配 dl-normal-item_*.csv 的文件合并为一个
- 保留第一个文件的表头，其余文件仅追加内容（忽略表头）
- 所有数据以字符串形式读取，确保数值不被转换（如 1 不会变成 1.0）
- 输出文件名为 dl-normal-item.csv，编码为 shift-jis
"""

import os
import glob
import pandas as pd

# ==================== 配置 ====================
SOURCE_DIR = r"D:\Users\Administrator\Desktop\PSE check\combine"   # 存放原始CSV的目录
OUTPUT_DIR = r"D:\Users\Administrator\Desktop\PSE check\check"   # 输出目录
OUTPUT_FILENAME = "dl-normal-item.csv"                           # 输出文件名
FILE_PATTERN = "dl-normal-item_*.csv"                           # 匹配的文件名模式
SORT_BY = "name"   # 排序方式：'name' 按文件名排序，'mtime' 按修改时间排序
OVERWRITE = True   # 如果目标文件已存在，是否覆盖（True=覆盖，False=跳过并提示）
# ================================================

def get_file_list():
    """获取匹配的文件列表，并按配置排序"""
    pattern = os.path.join(SOURCE_DIR, FILE_PATTERN)
    files = glob.glob(pattern)
    if not files:
        print(f"⚠️ 未找到匹配 '{pattern}' 的文件")
        return []
    if SORT_BY == "name":
        files.sort()
    elif SORT_BY == "mtime":
        files.sort(key=os.path.getmtime)
    else:
        print(f"⚠️ 未知的排序方式 '{SORT_BY}'，将使用文件名排序")
        files.sort()
    return files

def merge_csv():
    """执行合并操作"""
    files = get_file_list()
    if not files:
        return

    print(f"🔍 发现 {len(files)} 个CSV文件:")
    for f in files:
        print(f"   - {os.path.basename(f)}")

    # 检查输出文件是否已存在
    output_path = os.path.join(OUTPUT_DIR, OUTPUT_FILENAME)
    if os.path.exists(output_path) and not OVERWRITE:
        print(f"⚠️ 输出文件 {output_path} 已存在，且 OVERWRITE=False，跳过合并")
        return

    # 读取第一个文件（用作表头）
    try:
        first_df = pd.read_csv(files[0], encoding='shift-jis', dtype=str, keep_default_na=False)
    except UnicodeDecodeError:
        # 如果 shift-jis 解码失败，尝试 utf-8
        first_df = pd.read_csv(files[0], encoding='utf-8', dtype=str, keep_default_na=False)
        print("ℹ️ 第一个文件使用 UTF-8 编码读取")

    # 追加后续文件（跳过表头）
    for f in files[1:]:
        try:
            df = pd.read_csv(f, encoding='shift-jis', dtype=str, keep_default_na=False)
        except UnicodeDecodeError:
            df = pd.read_csv(f, encoding='utf-8', dtype=str, keep_default_na=False)
        # 注意：读取时使用 dtype=str，保证所有列作为字符串，避免类型推断
        first_df = pd.concat([first_df, df], ignore_index=True)

    # 写入输出文件（shift-jis 编码）
    first_df.to_csv(output_path, index=False, encoding='shift-jis')
    print(f"✅ 合并完成，共 {len(first_df)} 行数据（含表头行）")
    print(f"   输出文件: {output_path}")

if __name__ == "__main__":
    merge_csv()