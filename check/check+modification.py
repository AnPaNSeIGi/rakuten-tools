# 商品名、キャッチコピー、PC用商品説明文、スマートフォン用商品説明文、PC用販売説明文、ジャンルID、サーチ表示、注文ボタン、商品画像、SKU画像
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PSE 全流程工具（检查 + 审阅看板 + 上传CSV生成）
功能：
1. 检查阶段：硬规则分类 + AI 裁决 YELLOW 商品（仅判 PSE）
2. 审阅阶段：生成交互式看板，含本地翻译（商品名 & キャッチコピー）
3. 上传阶段：从看板导出的 pse_decisions.json 生成乐天批量更新CSV
"""

import os
import re
import json
import time
import pandas as pd
import requests
from html import escape
from collections import defaultdict
import translators as ts

# ==================== 配置区域 ====================
BASE_DIR = r"D:\Users\Administrator\Desktop\PSE check\check"

# 输入文件
INPUT_CSV = os.path.join(BASE_DIR, "dl-normal-item.csv")   # 原始商品 CSV
GENRE_JSON = os.path.join(BASE_DIR, "genre_tree.json")                      # 类目树 JSON

# 输出文件
OUTPUT_CSV = os.path.join(BASE_DIR, "pse_check_result.csv")                # 检查结果 CSV
OUTPUT_HTML = os.path.join(BASE_DIR, "pse_review_board.html")              # 审阅看板 HTML
OUTPUT_JSON = os.path.join(BASE_DIR, "pse_decisions.json")                 # 下架决策 JSON（看板导出）

# 缓存文件
PSE_CACHE_FILE = os.path.join(BASE_DIR, "pse_cache.json")                  # AI 判定缓存
TRANS_CACHE_FILE = os.path.join(BASE_DIR, "translation_cache.json")        # 翻译缓存

# DeepSeek API 配置
API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")   # 若未设置，运行时会提示输入
MODEL = "deepseek-chat"
API_URL = "https://api.deepseek.com/v1/chat/completions"
ENABLE_AI = True               # 是否启用 AI（若 False，则 YELLOW 全部标记待人工）
BATCH_SIZE = 20                # AI 每批最多处理商品数

# 图片基础 URL（用于拼接相对路径）
IMAGE_BASE_URL = "https://image.rakuten.co.jp/sirius01234/cabinet"

# 脚本运行模式：'check' / 'review' / 'all' / 'upload'
MODE = "all"

# 上传文件命名前缀
UPLOAD_PREFIX = "normal-item"
UPLOAD_EXT = ".csv"

# ===================================================

# ==================== 硬规则配置（同原脚本） ====================
FORCE_RED_PATH_KEYWORDS = [
    '家電', '照明', '電源', 'バッテリー', '充電', '配線',
    'コンセント', 'プラグ', 'ヒーター', '冷蔵', '洗濯',
    '調理家電', '美容家電', 'ヘルスケア', 'エアコン',
    '扇風機', '加湿器', '空気清浄', 'ドライヤー',
    'ヘアアイロン', 'シェーバー', 'マッサージ', 'ゲーム機',
    'パソコン', 'プリンター', 'モニター', 'スピーカー', 'アンプ',
]

FORCE_GREEN_PATH_KEYWORDS = [
    'CD・DVD', '書籍', '文房具', '食品', '飲料', '衣類',
    '靴', 'バッグ', 'アクセサリー', 'インテリア>クッション',
    'インテリア>カーテン', 'インテリア>ラグ', '収納',
    'キッチン用品', '食器', '調理器具', '掃除用品',
    'おもちゃ', 'ぬいぐるみ', 'スポーツ', 'アウトドア',
]

FORCE_RED_TEXT_KEYWORDS = [
    'AC100V', 'ACアダプタ', 'リチウムイオン', 'Li-ion',
    'コードレス', '充電式', 'アダプター', '変換プラグ',
    'コンセント', 'プラグ', 'バッテリー', '充電器'
]

SAFE_TEXT_KEYWORDS = ['綿', '紙', '布', '木製', '陶器', 'ガラス']

TRAP_OVERRIDES = [
    {'path_contains': 'オーディオ', 'leaf_contains': 'CD', 'action': 'GREEN'},
    {'path_contains': 'オーディオ', 'leaf_contains': 'DVD', 'action': 'GREEN'},
    {'path_contains': 'パソコン', 'leaf_contains': 'ソフトウェア', 'action': 'GREEN'},
    {'path_contains': 'ゲーム', 'leaf_contains': 'ソフト', 'action': 'GREEN'},
    {'path_contains': 'スマホ', 'leaf_contains': 'ケース', 'action': 'YELLOW'},
    {'path_contains': 'おもちゃ', 'leaf_contains': 'ぬいぐるみ', 'action': 'GREEN'},
    {'path_contains': 'おもちゃ', 'leaf_contains': '模型', 'action': 'YELLOW'},
]
# ====================================================

# ==================== 辅助函数 ====================
def build_path_map(json_data, parent_path=""):
    path_map = {}
    if isinstance(json_data, dict):
        for name, node in json_data.items():
            current_path = f"{parent_path}>{name}" if parent_path else name
            if isinstance(node, dict) and node.get('id'):
                path_map[node['id']] = current_path
            children = node.get('children') if isinstance(node, dict) else None
            if children:
                path_map.update(build_path_map(children, current_path))
    elif isinstance(json_data, list):
        for item in json_data:
            path_map.update(build_path_map(item, parent_path))
    return path_map

def extract_management_number(url_or_id):
    if not url_or_id:
        return ''
    if 'rakuten' in str(url_or_id):
        match = re.search(r'/([^/]+)$', str(url_or_id))
        if match:
            return match.group(1)
    return str(url_or_id).strip()

def get_api_key():
    if API_KEY:
        return API_KEY
    if not ENABLE_AI:
        return ""
    key = input("请输入 DeepSeek API Key（直接回车跳过）: ").strip()
    if not key:
        print("⚠️ 未提供 API Key，将跳过 AI 判断，YELLOW 标记为'待人工'")
        return ""
    return key

def classify_item(genre_path, full_text):
    """硬规则分类，返回 'RED','GREEN','YELLOW'"""
    # 最高优先级：文本强制红
    if any(kw in full_text for kw in FORCE_RED_TEXT_KEYWORDS):
        return 'RED'

    # 陷阱覆写
    leaf = genre_path.split('>')[-1] if '>' in genre_path else genre_path
    for rule in TRAP_OVERRIDES:
        if rule['path_contains'] in genre_path and rule['leaf_contains'] in leaf:
            if rule['action'] == 'GREEN':
                return 'GREEN'
            elif rule['action'] == 'YELLOW':
                return 'YELLOW'

    # 强制红（类目）
    if any(kw in genre_path for kw in FORCE_RED_PATH_KEYWORDS):
        return 'RED'

    # 强制绿（类目）
    if any(kw in genre_path for kw in FORCE_GREEN_PATH_KEYWORDS):
        if any(kw in full_text for kw in FORCE_RED_TEXT_KEYWORDS):
            return 'RED'
        return 'GREEN'

    # 辅助安全词
    has_safe = any(kw in full_text for kw in SAFE_TEXT_KEYWORDS)
    has_electric = any(kw in full_text for kw in FORCE_RED_TEXT_KEYWORDS)
    if has_safe and not has_electric:
        return 'GREEN'

    return 'YELLOW'

def call_deepseek_batch(product_items, api_key, max_retries=2):
    """
    批量询问 AI 每个商品是否需要 PSE
    product_items: list of dict，含 'mgr','name','path','catch'
    返回 dict {mgr: True/False}
    """
    if not api_key:
        return {}
    prompt_lines = []
    for item in product_items:
        prompt_lines.append(
            f"商品管理番号（商品URL）: {item['mgr']}\n"
            f"商品名: {item['name']}\n"
            f"ジャンルID: {item['path']}\n"
            f"キャッチコピー: {item['catch']}\n"
        )
    user_content = "\n---\n".join(prompt_lines)

    system_prompt = (
        "你是日本《电气用品安全法》合规专家。根据商品信息，判断该商品是否必须取得PSE认证。\n"
        "只回答 true（需要）或 false（不需要），不要输出其他文字。\n"
        "请按以下 JSON 数组格式输出，每个商品一个对象：\n"
        '[{"mgr": "商品管理番号（商品URL）", "pse_required": true/false}, ...]'
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content}
    ]
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": 0.1,
        "max_tokens": 200 * len(product_items),
        "top_p": 0.1,
        "stream": False
    }

    for attempt in range(max_retries):
        try:
            resp = requests.post(API_URL, headers=headers, json=payload, timeout=60)
            if resp.status_code == 200:
                content = resp.json()["choices"][0]["message"]["content"].strip()
                json_match = re.search(r'\[\s*\{.*\}\s*\]', content, re.DOTALL)
                if json_match:
                    try:
                        data = json.loads(json_match.group())
                        results = {}
                        for obj in data:
                            mgr = obj.get('mgr')
                            if mgr:
                                results[mgr] = obj.get('pse_required', False)
                        if results:
                            return results
                    except:
                        pass
                results = {}
                for line in content.splitlines():
                    line = line.strip()
                    if line.startswith('{') and line.endswith('}'):
                        try:
                            obj = json.loads(line)
                            mgr = obj.get('mgr')
                            if mgr:
                                results[mgr] = obj.get('pse_required', False)
                        except:
                            pass
                if results:
                    return results
                print("⚠️ 无法解析 AI 返回的 JSON，将重试")
            elif resp.status_code == 429:
                wait = 2 ** attempt
                print(f"⚠️ 限流，等待 {wait} 秒...")
                time.sleep(wait)
            else:
                print(f"⚠️ API 状态码 {resp.status_code}，重试 {attempt+1}/{max_retries}")
                time.sleep(1)
        except Exception as e:
            print(f"⚠️ 请求异常: {e}，重试 {attempt+1}/{max_retries}")
            time.sleep(1)
    return {}

# ==================== 本地翻译模块（带缓存） ====================
_translator = None
_translation_cache = {}

def load_translation_cache():
    global _translation_cache
    if os.path.exists(TRANS_CACHE_FILE):
        try:
            with open(TRANS_CACHE_FILE, 'r', encoding='utf-8') as f:
                _translation_cache = json.load(f)
        except:
            _translation_cache = {}
    else:
        _translation_cache = {}

def save_translation_cache():
    with open(TRANS_CACHE_FILE, 'w', encoding='utf-8') as f:
        json.dump(_translation_cache, f, ensure_ascii=False, indent=2)

def translate_jp_to_zh(text):
    """翻译日文到中文（带缓存），使用 translators 库，优先百度翻译"""
    if not text or not isinstance(text, str):
        return ''
    text = text.strip()
    if not text:
        return ''
    if text in _translation_cache:
        return _translation_cache[text]
    try:
        # 使用百度翻译（优先）
        result = ts.translate_text(
            text,
            translator='bing',        # 优先使用百度
            to_language='zh-CN',
            from_language='ja',
            timeout=10
        )
        _translation_cache[text] = result
        return result
    except Exception as e:
        print(f"⚠️ 百度翻译失败: {e}，尝试备用引擎...")
        try:
            # 若百度失败，降级使用 Google（或直接返回原文）
            result = ts.translate_text(
                text,
                translator='google',
                to_language='zh-CN',
                from_language='ja',
                timeout=10
            )
            _translation_cache[text] = result
            return result
        except Exception as e2:
            print(f"⚠️ 翻译失败: {e2}，保留原文")
            _translation_cache[text] = text
            return text

# ==================== 图片提取函数（用于审阅） ====================
def get_product_images(row):
    images = []
    for i in range(1, 21):
        col = f'商品画像パス{i}'
        if col in row and row[col]:
            path = str(row[col]).strip()
            if path:
                if path.startswith('/'):
                    full = IMAGE_BASE_URL + path
                else:
                    full = IMAGE_BASE_URL + '/' + path
                images.append(full)
    return images

def get_sp_images(row):
    images = []
    sp_desc = row.get('スマートフォン用商品説明文', '')
    if sp_desc and isinstance(sp_desc, str):
        urls = re.findall(r'<img\s+src="([^"]+)"', sp_desc, re.IGNORECASE)
        for url in urls:
            if url.startswith('http'):
                full = url
            elif url.startswith('/'):
                full = IMAGE_BASE_URL + url
            else:
                full = IMAGE_BASE_URL + '/' + url
            images.append(full)
    seen = set()
    unique = []
    for img in images:
        if img not in seen:
            seen.add(img)
            unique.append(img)
    return unique

def strip_images_from_html(html_text):
    if not html_text or not isinstance(html_text, str):
        return '（空）'
    cleaned = re.sub(r'<img[^>]*/?>', '', html_text, flags=re.IGNORECASE)
    cleaned = re.sub(r'\n\s*\n', '\n', cleaned)
    return cleaned.strip() or '（空）'

# ==================== 检查阶段 ====================
def run_check():
    print("=" * 70)
    print("🔍 开始执行检查阶段...")
    print("=" * 70)

    if not os.path.exists(GENRE_JSON):
        print(f"❌ 类目树文件 {GENRE_JSON} 不存在")
        return False
    with open(GENRE_JSON, 'r', encoding='utf-8') as f:
        genre_tree = json.load(f)
    path_map = build_path_map(genre_tree)
    print(f"✅ 已加载 {len(path_map)} 个ジャンルID的路径信息")

    if not os.path.exists(INPUT_CSV):
        print(f"❌ CSV 文件 {INPUT_CSV} 不存在")
        return False
    try:
        df = pd.read_csv(INPUT_CSV, encoding='shift-jis', dtype=str, keep_default_na=False)
    except:
        df = pd.read_csv(INPUT_CSV, encoding='utf-8', dtype=str, keep_default_na=False)
    print(f"✅ 读取 CSV，共 {len(df)} 行数据")

    required = ['商品管理番号（商品URL）', '商品名', 'ジャンルID']
    for col in required:
        if col not in df.columns:
            print(f"❌ CSV 缺少必要列: {col}")
            return False

    df['管理番号'] = df['商品管理番号（商品URL）'].astype(str).apply(extract_management_number)
    df['商品名'] = df['商品名'].fillna('')
    df['キャッチコピー'] = df.get('キャッチコピー', '').fillna('')
    df['PC説明'] = df.get('PC用商品説明文', '').fillna('')
    df['SP説明'] = df.get('スマートフォン用商品説明文', '').fillna('')
    df['全文'] = df['商品名'] + df['キャッチコピー'] + df['PC説明'] + df['SP説明']

    grouped = df.groupby('管理番号').first().reset_index()
    print(f"✅ 共 {len(grouped)} 个独立商品")

    flags = []
    paths = []
    for idx, row in grouped.iterrows():
        gid = str(row['ジャンルID']).strip()
        genre_path = path_map.get(gid, f"未知类目({gid})")
        paths.append(genre_path)
        full_text = row['全文']
        flag = classify_item(genre_path, full_text)
        flags.append(flag)

    grouped['genre_path'] = paths
    grouped['filter_flag'] = flags
    print("📊 硬规则分类结果:")
    print(grouped['filter_flag'].value_counts())

    pse_required = {}
    yellow_df = grouped[grouped['filter_flag'] == 'YELLOW']
    if ENABLE_AI and len(yellow_df) > 0:
        api_key = get_api_key()
        if api_key:
            items = []
            for idx, row in yellow_df.iterrows():
                items.append({
                    'mgr': row['商品管理番号（商品URL）'],
                    'name': row['商品名'],
                    'path': row['genre_path'],
                    'catch': row['キャッチコピー']
                })
            total_batches = (len(items) + BATCH_SIZE - 1) // BATCH_SIZE
            all_results = {}
            for i in range(0, len(items), BATCH_SIZE):
                batch = items[i:i+BATCH_SIZE]
                print(f"📤 发送第 {i//BATCH_SIZE+1}/{total_batches} 批 AI 请求（{len(batch)} 个商品）...")
                results = call_deepseek_batch(batch, api_key)
                all_results.update(results)
                time.sleep(0.5)
            for idx, row in yellow_df.iterrows():
                mgr = row['商品管理番号（商品URL）']
                verdict = all_results.get(mgr)
                if verdict is not None:
                    pse_required[mgr] = verdict
                else:
                    pse_required[mgr] = None
            with open(PSE_CACHE_FILE, 'w', encoding='utf-8') as f:
                json.dump(all_results, f, ensure_ascii=False, indent=2)
            print("✅ AI 裁决完成，缓存已保存")
        else:
            print("⏭️ 跳过 AI，所有 YELLOW 标记为待人工")
            for idx, row in yellow_df.iterrows():
                pse_required[row['商品管理番号（商品URL）']] = None
    else:
        if len(yellow_df) > 0:
            print("⏭️ AI 未启用，YELLOW 标记为待人工")
            for idx, row in yellow_df.iterrows():
                pse_required[row['商品管理番号（商品URL）']] = None

    def get_pse(row):
        flag = row['filter_flag']
        mgr = row['商品管理番号（商品URL）']
        if flag == 'RED':
            return True
        elif flag == 'GREEN':
            return False
        else:
            return pse_required.get(mgr, None)

    grouped['pse_required'] = grouped.apply(get_pse, axis=1)

    pse_map = grouped.set_index('商品管理番号（商品URL）')[['filter_flag', 'pse_required', 'genre_path']].to_dict(orient='index')
    df['filter_flag'] = df['商品管理番号（商品URL）'].map(lambda x: pse_map.get(x, {}).get('filter_flag', ''))
    df['pse_required'] = df['商品管理番号（商品URL）'].map(lambda x: pse_map.get(x, {}).get('pse_required', ''))
    df['genre_path'] = df['商品管理番号（商品URL）'].map(lambda x: pse_map.get(x, {}).get('genre_path', ''))
    df.to_csv(OUTPUT_CSV, index=False, encoding='utf-8-sig')
    print(f"✅ 检查结果已保存至 {OUTPUT_CSV}")

    print("\n📊 最终统计（检查阶段）:")
    print(df['filter_flag'].value_counts(dropna=False))
    print("\nPSE 判定分布:")
    print(df['pse_required'].value_counts(dropna=False))
    return True

# ==================== 审阅阶段 ====================
def run_review():
    print("=" * 70)
    print("📋 开始执行审阅阶段...")
    print("=" * 70)

    if not os.path.exists(OUTPUT_CSV):
        print(f"❌ 结果 CSV {OUTPUT_CSV} 不存在，请先运行检查阶段")
        return False
    df_result = pd.read_csv(OUTPUT_CSV, encoding='utf-8-sig', dtype=str, keep_default_na=False)
    print(f"✅ 加载结果 CSV，共 {len(df_result)} 行")

    if '管理番号' not in df_result.columns:
        df_result['管理番号'] = df_result['商品管理番号（商品URL）'].astype(str).apply(extract_management_number)
    df_unique = df_result.drop_duplicates(subset='管理番号', keep='first').copy()
    print(f"✅ 去重后共 {len(df_unique)} 个独立商品")

    filtered = df_unique[df_unique['filter_flag'].isin(['RED', 'YELLOW'])].copy()
    if filtered.empty:
        print("⚠️ 没有 RED 或 YELLOW 商品，无需生成看板")
        return True

    filtered['flag_order'] = filtered['filter_flag'].map({'RED': 0, 'YELLOW': 1})
    filtered = filtered.reset_index(drop=False)
    filtered = filtered.sort_values(['flag_order', 'index']).drop(columns=['flag_order', 'index'])
    print(f"✅ 共 {len(filtered)} 个商品（RED: {len(filtered[filtered['filter_flag']=='RED'])}，YELLOW: {len(filtered[filtered['filter_flag']=='YELLOW'])}）")

    load_translation_cache()
    print(f"📂 加载翻译缓存，现有 {len(_translation_cache)} 条")

    products = []
    for idx, row in filtered.iterrows():
        mgr = row['商品管理番号（商品URL）']
        name = row.get('商品名', '')
        catch = row.get('キャッチコピー', '')
        zh_name = translate_jp_to_zh(name)
        zh_catch = translate_jp_to_zh(catch)
        product_images = get_product_images(row)
        sp_images = get_sp_images(row)
        warehouse = row.get('倉庫指定', '')
        search = row.get('サーチ表示', '')
        status_info = []
        if warehouse == '0':
            status_info.append('倉庫: 上架')
        elif warehouse == '1':
            status_info.append('倉庫: 下架')
        if search == '0':
            status_info.append('表示: 非表示')
        elif search == '1':
            status_info.append('表示: 表示')
        status_str = ' | '.join(status_info)

        flag = row['filter_flag']
        pse = row.get('pse_required', '')
        if flag == 'RED':
            pse_display = '🔴 硬规则判定：需PSE'
        elif flag == 'YELLOW':
            if pse == 'True':
                pse_display = '🟡 AI判定：需PSE'
            elif pse == 'False':
                pse_display = '🟢 AI判定：无需PSE'
            else:
                pse_display = '⚠️ 待人工复核'
        else:
            pse_display = ''

        pc_desc = row.get('PC用商品説明文', '') or '（空）'
        sp_desc_raw = row.get('スマートフォン用商品説明文', '')
        sp_desc_text = strip_images_from_html(sp_desc_raw)

        products.append({
            'mgr': mgr,
            'flag': flag,
            'name': name,
            'catch': catch,
            'zh_name': zh_name,
            'zh_catch': zh_catch,
            'status_str': status_str,
            'pse_display': pse_display,
            'product_images': product_images,
            'sp_images': sp_images,
            'pc_desc': pc_desc,
            'sp_desc': sp_desc_text,
        })

    save_translation_cache()
    print(f"✅ 翻译缓存已保存（共 {len(_translation_cache)} 条）")

    html_content = generate_html(products)
    with open(OUTPUT_HTML, 'w', encoding='utf-8') as f:
        f.write(html_content)
    print(f"✅ 审阅看板已生成: {OUTPUT_HTML}")

    with open(OUTPUT_JSON, 'w', encoding='utf-8') as f:
        json.dump({"下架商品管理番号（商品URL）": []}, f, ensure_ascii=False, indent=2)
    print(f"✅ 决策 JSON 模板已生成: {OUTPUT_JSON}")

    return True

# ==================== HTML 生成 ====================
def generate_html(products):
    products_json = json.dumps(products, ensure_ascii=False)
    html = f'''<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>PSE 审阅看板</title>
<style>
    * {{ box-sizing: border-box; margin:0; padding:0; }}
    body {{ font-family: "Hiragino Sans", "Microsoft YaHei", sans-serif; background: #1a1a2e; color: #eee; padding:0; margin:0; height:100vh; overflow:hidden; }}
    .app {{ display:flex; flex-direction:column; height:100vh; }}
    .header {{ background:#16213e; padding:12px 24px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; border-bottom:2px solid #0f3460; }}
    .header h1 {{ font-size:20px; color:#e94560; }}
    .header .stats {{ font-size:14px; color:#aaa; }}
    .header-actions {{ display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
    .header-actions .page-jump {{ display:flex; align-items:center; gap:6px; }}
    .header-actions .page-jump input {{ width:60px; padding:4px 6px; border-radius:4px; border:1px solid #2d4059; background:#0f3460; color:#eee; text-align:center; }}
    .header-actions .page-jump button {{ padding:4px 12px; border:none; border-radius:4px; cursor:pointer; background:#2d4059; color:#eee; }}
    .header-actions .page-jump button:hover {{ background:#3d5a78; }}
    .btn {{ padding:6px 16px; border:none; border-radius:6px; font-size:13px; cursor:pointer; transition:0.2s; background:#0f3460; color:#eee; }}
    .btn:hover {{ background:#1a4a7a; }}
    .btn-export {{ background:#e94560; color:#fff; }}
    .btn-export:hover {{ background:#c73652; }}
    .btn-reset {{ background:#2d4059; }}
    .btn-reset:hover {{ background:#3d5a78; }}
    .btn-save {{ background:#2e7d32; color:#fff; }}
    .btn-save:hover {{ background:#1b5e20; }}

    .main {{ flex:1; overflow:hidden; display:flex; flex-direction:column; padding:20px; }}
    .product-card {{ background:#16213e; border-radius:12px; padding:20px; flex:1; overflow-y:auto; border-left:6px solid #e94560; }}
    .product-card.flag-red {{ border-left-color:#e94560; }}
    .product-card.flag-yellow {{ border-left-color:#f0a500; }}
    .product-card.decision-down {{ background:#1a1a2e; opacity:0.7; }}

    .product-card .flag-badge {{ display:inline-block; padding:2px 12px; border-radius:12px; font-size:12px; font-weight:bold; margin-bottom:8px; }}
    .flag-red .flag-badge {{ background:#e94560; color:#fff; }}
    .flag-yellow .flag-badge {{ background:#f0a500; color:#000; }}

    .product-card .mgr {{ font-size:14px; color:#aaa; margin-bottom:4px; }}
    .product-card .name {{ font-size:22px; font-weight:bold; margin-bottom:4px; }}
    .product-card .zh-name {{ font-size:18px; color:#7ec8e3; margin-bottom:4px; }}
    .product-card .catch {{ font-size:15px; color:#aaa; margin-bottom:4px; }}
    .product-card .zh-catch {{ font-size:14px; color:#7ec8e3; margin-bottom:8px; }}
    .product-card .pse-status {{ font-size:16px; font-weight:bold; margin:8px 0; }}

    .image-section {{ margin:8px 0 12px 0; }}
    .image-section .section-label {{ font-size:13px; color:#888; margin-bottom:6px; font-weight:bold; }}
    .thumbs {{ display:flex; flex-wrap:wrap; gap:6px; padding:8px; background:#0a0a1a; border-radius:6px; min-height:50px; }}
    .thumb-item {{ width:120px; height:120px; border-radius:4px; overflow:hidden; cursor:pointer; border:1px solid #2d4059; flex-shrink:0; background:#0f3460; }}
    .thumb-item img {{ width:100%; height:100%; object-fit:contain; }}
    .no-image {{ padding:10px 0; color:#555; font-size:13px; }}

    .desc-section {{ margin-top:12px; border:1px solid #2d4059; border-radius:6px; overflow:hidden; }}
    .desc-label {{ padding:6px 14px; background:#0f3460; font-weight:bold; font-size:13px; border-bottom:1px solid #2d4059; }}
    .desc-content {{ padding:12px 14px; font-size:14px; line-height:1.8; max-height:250px; overflow-y:auto; background:#0a0a1a; color:#ccc; }}
    .desc-content img {{ max-width:100%; height:auto; }}

    .footer {{ padding:12px 20px; background:#16213e; border-top:2px solid #0f3460; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; }}
    .footer .nav {{ display:flex; gap:12px; align-items:center; }}
    .footer .nav button {{ padding:8px 20px; border:none; border-radius:6px; font-size:16px; cursor:pointer; background:#0f3460; color:#eee; }}
    .footer .nav button:hover {{ background:#1a4a7a; }}
    .footer .nav .counter {{ font-size:16px; color:#aaa; }}
    .footer .actions {{ display:flex; gap:10px; align-items:center; }}
    .footer .actions .badge {{ padding:4px 12px; border-radius:20px; font-size:13px; font-weight:bold; background:#2d4059; color:#eee; }}
    .footer .actions .badge.down {{ background:#e94560; color:#fff; }}
    .footer .actions .badge.keep {{ background:#2e7d32; color:#fff; }}

    .modal {{ display:none; position:fixed; z-index:9999; top:0; left:0; width:100%; height:100%; background:rgba(0,0,0,0.9); align-items:center; justify-content:center; }}
    .modal.active {{ display:flex; }}
    .modal img {{ max-width:95%; max-height:95%; object-fit:contain; }}
    .modal .close {{ position:absolute; top:20px; right:30px; color:#fff; font-size:40px; cursor:pointer; }}

    .toast {{ position:fixed; bottom:100px; right:30px; padding:12px 24px; border-radius:8px; color:#fff; font-weight:bold; z-index:9998; animation:slideUp 0.3s; background:#2d4059; }}
    .toast.success {{ background:#2e7d32; }}
    .toast.error {{ background:#e94560; }}
    .toast.info {{ background:#1a4a7a; }}
    @keyframes slideUp {{ from {{ transform:translateY(50px); opacity:0; }} to {{ transform:translateY(0); opacity:1; }} }}

    @media (max-width:600px) {{
        .header {{ flex-direction:column; align-items:stretch; }}
        .footer {{ flex-direction:column; align-items:stretch; }}
        .footer .actions {{ justify-content:center; }}
        .thumb-item {{ width:60px; height:60px; }}
    }}
</style>
</head>
<body>
<div class="app">
    <div class="header">
        <div><h1>📋 PSE 审阅看板</h1><div class="stats">总数: <span id="totalCount">0</span> 件（RED: <span id="redCount">0</span> | YELLOW: <span id="yellowCount">0</span>）</div></div>
        <div class="header-actions">
            <div class="page-jump">
                <span style="color:#aaa;font-size:13px;">跳转</span>
                <input type="number" id="pageInput" min="1" placeholder="页" value="1">
                <button onclick="jumpToPage()">GO</button>
            </div>
            <button class="btn btn-save" onclick="saveProgress()">💾 保存进度</button>
            <button class="btn btn-export" onclick="exportJSON()">📤 导出下架清单</button>
            <button class="btn btn-reset" onclick="resetAll()">🔄 重置所有</button>
            <button class="btn btn-reset" onclick="toggleFilter()">🔍 筛选下架</button>
        </div>
    </div>
    <div class="main" id="productContainer"></div>
    <div class="footer">
        <div class="nav">
            <button onclick="prevProduct()">◀</button>
            <span class="counter" id="counterDisplay">1 / 1</span>
            <button onclick="nextProduct()">▶</button>
        </div>
        <div class="actions">
            <span class="badge" id="statusBadge">保留</span>
            <span style="color:#888;font-size:12px;">快捷键: ← → 翻页 | D 下架 | K 保留 | R 筛选 | E 导出 | S 保存进度</span>
        </div>
    </div>
</div>
<div class="modal" id="imageModal" onclick="closeModal()"><span class="close">&times;</span><img id="modalImage" src=""></div>
<script>
    const products = {products_json};
    let currentIndex = 0;
    let decisions = {{}};
    let filterDownOnly = false;

    // 初始化决策
    products.forEach((p, i) => {{
        decisions[p.mgr] = 'keep';
    }});

    // 统计
    const redCount = products.filter(p => p.flag === 'RED').length;
    const yellowCount = products.filter(p => p.flag === 'YELLOW').length;
    document.getElementById('redCount').textContent = redCount;
    document.getElementById('yellowCount').textContent = yellowCount;

    // ----- 进度保存与恢复 -----
    function saveProgress() {{
        const data = {{
            decisions: decisions,
            currentIndex: currentIndex,
            filterDownOnly: filterDownOnly,
            timestamp: Date.now()
        }};
        localStorage.setItem('pse_review_progress', JSON.stringify(data));
        showToast('✅ 进度已保存（' + products.length + '件，当前第' + (currentIndex+1) + '页）', 'success');
    }}

    function loadProgress() {{
        const raw = localStorage.getItem('pse_review_progress');
        if (!raw) return false;
        try {{
            const data = JSON.parse(raw);
            // 验证数据有效性（商品数量可能变化）
            if (!data.decisions || typeof data.decisions !== 'object') return false;
            // 合并决策（仅保留当前商品列表中的）
            let loadedCount = 0;
            for (const mgr in data.decisions) {{
                if (decisions.hasOwnProperty(mgr)) {{
                    decisions[mgr] = data.decisions[mgr];
                    loadedCount++;
                }}
            }}
            // 恢复索引和筛选状态
            if (typeof data.currentIndex === 'number' && data.currentIndex >= 0 && data.currentIndex < products.length) {{
                currentIndex = data.currentIndex;
            }}
            if (typeof data.filterDownOnly === 'boolean') {{
                filterDownOnly = data.filterDownOnly;
            }}
            showToast('📂 已恢复进度（' + loadedCount + '件决策，第' + (currentIndex+1) + '页）', 'info');
            return true;
        }} catch(e) {{
            console.warn('进度恢复失败', e);
            return false;
        }}
    }}

    // 页面加载时自动恢复
    loadProgress();

    // ----- 显示列表辅助 -----
    function getDisplayList() {{
        if (filterDownOnly) {{
            return products.map((p,i) => {{ return {{index:i, mgr:p.mgr, decision:decisions[p.mgr]}}; }})
                          .filter(item => item.decision === 'down')
                          .map(item => item.index);
        }} else {{
            return products.map((p,i) => i);
        }}
    }}

    // ----- 跳转到指定页 -----
    function jumpToPage() {{
        const input = document.getElementById('pageInput');
        let page = parseInt(input.value);
        if (isNaN(page) || page < 1) page = 1;
        const list = getDisplayList();
        if (list.length === 0) {{
            showToast('当前筛选后无商品', 'info');
            return;
        }}
        // 页码转索引（页码从1开始）
        let idx = page - 1;
        if (idx >= list.length) {{
            idx = list.length - 1;
            showToast('已跳转到最后一页', 'info');
        }}
        currentIndex = list[idx];
        render();
        input.value = idx + 1;
    }}

    // ----- 渲染函数（与原相同，只添加了滚动到顶部） -----
    function render() {{
        const list = getDisplayList();
        if (list.length === 0) {{
            document.getElementById('productContainer').innerHTML = '<div style="color:#888;text-align:center;padding:40px;">暂无符合条件的商品</div>';
            document.getElementById('counterDisplay').textContent = '0 / 0';
            return;
        }}
        if (list.indexOf(currentIndex) === -1) {{
            currentIndex = list[0];
        }}
        const idx = currentIndex;
        const p = products[idx];
        const dec = decisions[p.mgr] || 'keep';
        const container = document.getElementById('productContainer');
        const isDown = dec === 'down';

        const card = document.createElement('div');
        card.className = 'product-card flag-' + p.flag.toLowerCase() + (isDown ? ' decision-down' : '');

        // 标签
        const badge = document.createElement('div');
        badge.className = 'flag-badge';
        badge.textContent = p.flag === 'RED' ? '🔴 RED（需PSE）' : '🟡 YELLOW（待AI判）';
        card.appendChild(badge);

        // 管理番号 & 状态
        const mgrDiv = document.createElement('div');
        mgrDiv.className = 'mgr';
        mgrDiv.textContent = '📌 ' + p.mgr + ' | ' + p.status_str;
        card.appendChild(mgrDiv);

        // 商品名原文
        const nameDiv = document.createElement('div');
        nameDiv.className = 'name';
        nameDiv.textContent = p.name;
        card.appendChild(nameDiv);
        // 中文翻译
        if (p.zh_name) {{
            const zhName = document.createElement('div');
            zhName.className = 'zh-name';
            zhName.textContent = '🇨🇳 ' + p.zh_name;
            card.appendChild(zhName);
        }}

        // キャッチコピー原文
        const catchDiv = document.createElement('div');
        catchDiv.className = 'catch';
        catchDiv.textContent = p.catch;
        card.appendChild(catchDiv);
        // 中文翻译
        if (p.zh_catch) {{
            const zhCatch = document.createElement('div');
            zhCatch.className = 'zh-catch';
            zhCatch.textContent = '🇨🇳 ' + p.zh_catch;
            card.appendChild(zhCatch);
        }}

        // PSE状态
        const pseDiv = document.createElement('div');
        pseDiv.className = 'pse-status';
        pseDiv.innerHTML = p.pse_display;
        card.appendChild(pseDiv);

        // 商品画像
        const prodSection = document.createElement('div');
        prodSection.className = 'image-section';
        const prodLabel = document.createElement('div');
        prodLabel.className = 'section-label';
        prodLabel.textContent = '🖼️ 商品画像（パス1~20）';
        prodSection.appendChild(prodLabel);
        const prodThumbs = document.createElement('div');
        prodThumbs.className = 'thumbs';
        if (p.product_images.length) {{
            p.product_images.forEach(url => {{
                const thumb = document.createElement('div');
                thumb.className = 'thumb-item';
                thumb.onclick = () => openImage(url);
                const img = document.createElement('img');
                img.src = url;
                img.referrerPolicy = 'no-referrer';
                img.loading = 'lazy';
                img.onerror = function() {{ this.style.display = 'none'; }};
                thumb.appendChild(img);
                prodThumbs.appendChild(thumb);
            }});
        }} else {{
            prodThumbs.innerHTML = '<div class="no-image">📷 画像なし</div>';
        }}
        prodSection.appendChild(prodThumbs);
        card.appendChild(prodSection);

        // SP画像
        const spSection = document.createElement('div');
        spSection.className = 'image-section';
        const spLabel = document.createElement('div');
        spLabel.className = 'section-label';
        spLabel.textContent = '📱 SP画像（説明文から抽出）';
        spSection.appendChild(spLabel);
        const spThumbs = document.createElement('div');
        spThumbs.className = 'thumbs';
        if (p.sp_images.length) {{
            p.sp_images.forEach(url => {{
                const thumb = document.createElement('div');
                thumb.className = 'thumb-item';
                thumb.onclick = () => openImage(url);
                const img = document.createElement('img');
                img.src = url;
                img.referrerPolicy = 'no-referrer';
                img.loading = 'lazy';
                img.onerror = function() {{ this.style.display = 'none'; }};
                thumb.appendChild(img);
                spThumbs.appendChild(thumb);
            }});
        }} else {{
            spThumbs.innerHTML = '<div class="no-image">📷 画像なし</div>';
        }}
        spSection.appendChild(spThumbs);
        card.appendChild(spSection);

        // PC説明文
        const pcSection = document.createElement('div');
        pcSection.className = 'desc-section';
        pcSection.innerHTML = '<div class="desc-label">🖥️ PC用説明文</div><div class="desc-content">' + p.pc_desc + '</div>';
        card.appendChild(pcSection);

        // SP説明文（文字のみ）
        const spDescSection = document.createElement('div');
        spDescSection.className = 'desc-section';
        spDescSection.innerHTML = '<div class="desc-label">📱 SP用説明文（文字のみ）</div><div class="desc-content">' + escapeHtml(p.sp_desc) + '</div>';
        card.appendChild(spDescSection);

        container.innerHTML = '';
        container.appendChild(card);

        const listPos = list.indexOf(idx) + 1;
        document.getElementById('counterDisplay').textContent = listPos + ' / ' + list.length;
        document.getElementById('totalCount').textContent = products.length;
        const badgeStatus = document.getElementById('statusBadge');
        if (isDown) {{
            badgeStatus.textContent = '🗑️ 下架';
            badgeStatus.className = 'badge down';
        }} else {{
            badgeStatus.textContent = '✅ 保留';
            badgeStatus.className = 'badge keep';
        }}
        // 更新页码输入框
        document.getElementById('pageInput').value = listPos;
    }}

    // ----- 其余函数（nextProduct, prevProduct, toggleDecision, toggleFilter, resetAll, exportJSON, openImage, closeModal, escapeHtml, showToast）与原相同 -----
    function nextProduct() {{
        const list = getDisplayList();
        if (list.length === 0) return;
        let pos = list.indexOf(currentIndex);
        if (pos === -1) pos = 0;
        pos = (pos + 1) % list.length;
        currentIndex = list[pos];
        render();
    }}

    function prevProduct() {{
        const list = getDisplayList();
        if (list.length === 0) return;
        let pos = list.indexOf(currentIndex);
        if (pos === -1) pos = 0;
        pos = (pos - 1 + list.length) % list.length;
        currentIndex = list[pos];
        render();
    }}

    function toggleDecision() {{
        const p = products[currentIndex];
        const current = decisions[p.mgr];
        const newDec = (current === 'down') ? 'keep' : 'down';
        decisions[p.mgr] = newDec;
        render();
        showToast(p.mgr + (newDec==='down' ? ' → 下架' : ' → 保留'), newDec==='down' ? 'error' : 'success');
    }}

    function toggleFilter() {{
        filterDownOnly = !filterDownOnly;
        const list = getDisplayList();
        if (list.length === 0) {{
            showToast('没有已下架的商品', 'info');
            filterDownOnly = false;
            return;
        }}
        currentIndex = list[0];
        render();
        showToast(filterDownOnly ? '仅显示下架商品' : '显示全部', 'info');
    }}

    function resetAll() {{
        if (!confirm('重置所有决策？')) return;
        products.forEach(p => decisions[p.mgr] = 'keep');
        filterDownOnly = false;
        currentIndex = 0;
        render();
        showToast('已重置所有决策', 'success');
    }}

    function exportJSON() {{
        const downList = products.filter(p => decisions[p.mgr] === 'down').map(p => p.mgr);
        const obj = {{ "下架商品管理番号（商品URL）": downList }};
        const blob = new Blob([JSON.stringify(obj, null, 2)], {{type:'application/json'}});
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = 'pse_decisions.json';
        a.click();
        URL.revokeObjectURL(a.href);
        showToast('✅ JSON已导出（下架 ' + downList.length + ' 件）', 'success');
    }}

    function openImage(url) {{
        document.getElementById('modalImage').src = url;
        document.getElementById('imageModal').classList.add('active');
    }}
    function closeModal() {{ document.getElementById('imageModal').classList.remove('active'); }}

    function escapeHtml(text) {{
        const div = document.createElement('div');
        div.textContent = text;
        return div.innerHTML;
    }}

    function showToast(msg, type) {{
        const t = document.createElement('div');
        t.className = 'toast ' + (type==='error'?'error':type==='success'?'success':'info');
        t.textContent = msg;
        document.body.appendChild(t);
        setTimeout(() => t.remove(), 2000);
    }}

    // 键盘事件
    document.addEventListener('keydown', function(e) {{
        if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {{ e.preventDefault(); nextProduct(); }}
        else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {{ e.preventDefault(); prevProduct(); }}
        else if (e.key === 'd' || e.key === 'D') {{ e.preventDefault(); toggleDecision(); }}
        else if (e.key === 'k' || e.key === 'K') {{ e.preventDefault(); if (decisions[products[currentIndex].mgr] === 'down') {{ toggleDecision(); }} }}
        else if (e.key === 'r' || e.key === 'R') {{ e.preventDefault(); toggleFilter(); }}
        else if (e.key === 'e' || e.key === 'E') {{ e.preventDefault(); exportJSON(); }}
        else if (e.key === 's' || e.key === 'S') {{ e.preventDefault(); saveProgress(); }}
        else if (e.key === 'Escape') {{ closeModal(); }}
    }});

    // 初始渲染
    render();
</script>
</body>
</html>
'''
    return html

# ==================== 上传文件生成 ====================
def get_next_upload_filename():
    """扫描 BASE_DIR 下已有的 normal-item*.csv，返回下一个可用编号"""
    import re
    existing = [f for f in os.listdir(BASE_DIR) if f.startswith(UPLOAD_PREFIX) and f.endswith(UPLOAD_EXT)]
    nums = []
    for f in existing:
        m = re.search(rf'{UPLOAD_PREFIX}(\d+)\.csv', f)
        if m:
            nums.append(int(m.group(1)))
    next_num = max(nums) + 1 if nums else 1
    return f"{UPLOAD_PREFIX}{next_num:02d}{UPLOAD_EXT}"

def run_upload():
    print("=" * 70)
    print("📦 生成下架上传CSV文件...")
    print("=" * 70)

    json_path = os.path.join(BASE_DIR, "pse_decisions.json")
    if not os.path.exists(json_path):
        print(f"❌ 未找到决策JSON文件: {json_path}")
        print("   请先在审阅看板中按 E 键导出决策，并将下载的 pse_decisions.json 放到此目录。")
        return False

    with open(json_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
        down_list = data.get('下架商品管理番号（商品URL）', [])
        if not down_list:
            print("⚠️ JSON 中未包含任何下架商品，退出")
            return False

    all_down = list(set(down_list))
    print(f"📋 总计需要下架的商品数量: {len(all_down)}")

    df = pd.DataFrame({
        '商品管理番号（商品URL）': all_down,
        '倉庫指定': '1',
        'サーチ表示': '0',
        '注文ボタン': '0'
    })

    output_file = os.path.join(BASE_DIR, get_next_upload_filename())
    df.to_csv(output_file, index=False, encoding='shift-jis')
    print(f"\n✅ 下架上传文件已生成: {output_file}")
    print(f"   包含 {len(df)} 件商品")
    print("\n📌 此文件可直接用于乐天后台批量更新商品信息。")
    return True

# ==================== 主入口 ====================
def main():
    print("\n" + "=" * 70)
    print("🚀 PSE 全流程工具（检查 + 审阅看板 + 上传CSV生成）")
    print("=" * 70 + "\n")

    if MODE == "upload":
        run_upload()
        return

    if MODE in ("check", "all"):
        if not run_check():
            print("❌ 检查阶段失败，终止")
            return
    if MODE in ("review", "all"):
        if not run_review():
            print("❌ 审阅阶段失败，终止")
            return

    print("\n" + "=" * 70)
    print("🎉 全部流程完成！")
    print(f"📂 输出目录: {BASE_DIR}")
    print(f"   - 检查结果 CSV: {OUTPUT_CSV}")
    print(f"   - 审阅看板 HTML: {OUTPUT_HTML}")
    print(f"   - 决策 JSON 模板: {OUTPUT_JSON}")
    print("=" * 70)

if __name__ == "__main__":
    main()