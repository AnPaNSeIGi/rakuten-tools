# PSE 合规检查工具

乐天商品 PSE 认证合规检查工具，用于没有对产品进行统一管理，实时登记，且产品数量大的乐天店铺，通过AI辅助。

# 该店铺必须开通商品一括編集功能。

# CSVダウンロード时，需选择项目：商品名、キャッチコピー、PC用商品説明文、スマートフォン用商品説明文、PC用販売説明文、ジャンルID、サーチ表示、注文ボタン、商品画像、SKU画像

# AI调用成本：（deepseek-chat）10000个YELLOW商品	约 ¥1-3
该代码只对：通过ジャンルID硬规则分类为为 YELLOW（中立） 的产品的【商品管理番号（商品URL）、商品名、ジャンルID、キャッチコピー】进行识别，每次请求最多携带 BATCH_SIZE（默认20）个商品，输出内容：一个JSON数组，每个商品返回 true/false。

## 🔑 DeepSeek API 密钥设置

本工具对 YELLOW（中立）商品调用 DeepSeek API 进行 PSE 判定。你需要一个 DeepSeek API Key 才能使用 AI 功能。

### 1. 获取 API Key

1. 访问 [DeepSeek Platform](https://platform.deepseek.com/)
2. 注册/登录账号
3. 进入控制台 → API Keys
4. 点击「创建 API Key」，复制生成的密钥

### 2. 设置环境变量（推荐）

打开「系统属性」→「高级」→「环境变量」

在「用户变量」中点击「新建」

变量名：DEEPSEEK_API_KEY

变量值：sk-你的API密钥

点击「确定」并重启终端



## 📦 功能概述

- **检查阶段**：通过乐天复杂的ジャンルID进行硬规则分类（RED / GREEN / YELLOW）+ AI 通过识别标题和ジャンルID裁决 YELLOW 商品

- **审阅阶段**：推荐科学上网，进行浏览，否则里面的图片显示不出来。生成交互式 HTML 看板，支持下架/保留决策、进度保存、页码跳转。（进度保存时，会在检查的浏览器里生成localStorage，下次开机还能继续检查，除非清掉缓存，或者就换了浏览器）

- **上传阶段**：从看板导出的 JSON 自动生成乐天批量更新 CSV。（一步到位生成下架、非表示、关闭下单按钮的normal-item.csv，直接上传即可按上述要求处理涉事产品）

- **CSV 合并**：独立工具，将多个分割的 CSV 文件合并为一个。（店铺产品过多时，单次产品下载会产生多个CSV，此时可用合并工具一键合并）


## 📂 目录结构
PSE-check/
├── check/
│ ├── check.py # 主程序（原始文件）
│ └── genre_tree.json # 乐天类目树（原始文件）
│ └── dl-normal-item.csv（通过合并工具自动输出的文件／或FTP直接下载下来的文档）
# 若是直接下载下来的单个文件dl-normal-item_xxxxxxxxx-x.csv，需要改名为【dl-normal-item.csv】
│ └── pse_check_result.csv （代码运行的中间结果，不用管）
│ └── pse_review_board.html
# 这是主要用于检查交互的html文件，用于实际检查、判断问题产品。
│ └── translation_cache.json（这是本地翻译模块的缓存，多次使用时命中则提升速度，每次使用完建议保留）
│ └── pse_decisions.json（代码运行的中间结果，里面记录的是你检查进行下架处理的管理番号，html交互页面点击导出，即可下载下来，代码运行时会生成一个空白的pse_decisions.json，不用管）
├── combine/
│ └── combine.py # CSV 合并工具（原始文件）
│ └──dl-normal-item_20260811115441-1.csv(从乐天直接下载的文件)
│ └──.....
├── requirements.txt # Python 依赖（原始文件）
└── README.md # 项目说明（原始文件）

