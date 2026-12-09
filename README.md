# 微信 AI 自动回复助手

微信单聊自动回复助手：用外部 UI 自动化操作微信电脑版收发消息，后端用 LangGraph 做「回不回 / 查不查知识库 / 转不转本人」的决策，并带一个网页控制台管理知识库、会话、转本人记录和运行状态。

- 不改微信客户端、不装插件、不走协议模拟登录，只是截图 + OCR + 模拟点击
- 遇到答不了的问题，不硬编，改为通过 clawbot 通知本人，并把该好友加入黑名单
- 知识库按微信账号隔离，可以手机发文件入库，也可以网页上传和就地编辑

默认提供的是一套**通用**的助理提示词，不绑定任何行业，装好就能用。要换成特定人设（店铺客服、销售助理、个人助理等），在控制台「设置 → 人设」里直接改：提示词按微信账号隔离保存，改完立即生效，不会写回代码。代码里的 `DEFAULT_CONFIG` 只是某个字段没填时的兜底值，页面保存过的值优先。

> **⚠️ 免责声明 (Disclaimer)**
>
> - 本项目仅供技术交流与计算机视觉/自动化技术学习研究使用；
> - 本项目不涉及任何反编译、DLL 注入或针对微信协议的破解篡改，全流程遵循 Windows 标准窗口消息与辅助感知交互规范；
> - 请合理配置并使用自动化助手，使用者须自行承担使用过程中的相关法律与合规责任。

## 功能

| 模块   | 能力                                                                            |
| ---- | ----------------------------------------------------------------------------- |
| 自动回复 | 识别来新消息、拟人延迟、合并连发消息、生成一条回复并发送；支持纯文字、图片/表情包、语音转文字                               |
| 决策   | 判断无需回复（收尾、表情、通知）→ 静默；需要事实 → 先检索知识库再回答；答不了或客户要求找本人 → 转本人                       |
| 质检   | 独立模型复核候选回复（是否编造数字、是否超长、是否客服腔），不合格带反馈重写，两次不过转本人                                |
| 知识库  | 支持 txt / md / csv / docx / pdf；手机 clawbot 发文件或文字直接入库；网页查看全文、就地编辑、启停、检索测试、重建索引 |
| 转本人  | clawbot 给本人发通知；自动拉黑；通知失败自动补发并在首页告警；可手动重发、解除黑名单恢复自动回复                          |
| 记忆   | 给模型的最近 20 条原文 + 常驻画像（每轮注入）+ 事件记忆（按相关度检索注入）；超长对话自动压缩                           |
| 账号隔离 | 多微信账号，各自的白名单、黑名单、人设、提示词、模型配置、知识库、会话完全独立                                       |
| 控制台  | 网页启停微信脚本、隐藏微信至离屏、看运行日志、沙盒预演、大盘告警                                              |

## 架构

```
┌─────────────────┐   HTTP    ┌──────────────────────────────────────┐
│ worker          │──────────▶│ 后端 FastAPI (127.0.0.1:8787)        │
│ vendor 微信自动化│◀──────────│  ├ LangGraph 决策图                  │
│ 截图/OCR/点击/发送│  回复内容  │  ├ 知识库 RAG（BM25 + 向量 RRF）      │
└─────────────────┘           │  ├ 会话记忆（常驻 + 事件）            │
        │                     │  ├ 转本人（clawbot 通知）             │
        │ Win32 API            │  └ SQLite (data/attendant.db)        │
        ▼                     └──────────────────────────────────────┘
   微信电脑版                              ▲
                                    网页控制台 (React)
```

关键点：**微信读写的每一行代码都在 `vendor/wechat_bot` 里，本项目不改它**。`worker/device.py` 只把它包成几个原语（抓图、识别、发送、定位窗口），并把原版「直连大模型」的 `generate_ai_reply` 替换成「问后端」，其余收发时序、扫码、防抖、发送校验全部沿用原版。

### 决策图

```mermaid
flowchart TD
    START --> guard{门禁}
    guard -->|重复回执 / 黑名单 / 关闭自动回复| END1[静默]
    guard -->|命中「找本人」关键词| escalate
    guard -->|通过| decide[决策]

    decide -->|申请检索| retrieve[检索知识库]
    retrieve --> decide
    decide -->|无需回复| END2[静默]
    decide -->|转本人| escalate
    decide -->|有回复| evaluate{质检}

    evaluate -->|通过| END3[发出]
    evaluate -->|不通过，第 1 次| decide
    evaluate -->|不通过，第 2 次| escalate

    escalate[通知本人 + 拉黑] --> END4[静默]
```

- 检索最多发生一次，检索完必须回到决策层再作答
- 单次模型调用 45 秒 < 整链预算 80 秒 < worker 等待 100 秒，后端一定先于 worker 返回
- 模型调用失败、限流、输出无法解析属于**系统故障**：只静默，不拉黑、不通知、不登记回执，模型恢复后客户再发消息会重新处理

## 目录结构

```
backend/            FastAPI 后端
  app/agents/       决策图、门禁、质检、提示词、回复红线
  app/rag/          切片、向量化、混合检索、文档解析
  app/services/     微信配置、账号隔离、记忆、转本人、clawbot、worker 控制
  app/api/          HTTP 接口
  run.py            启动入口
frontend/           React + Vite 控制台（构建产物由后端托管）
worker/             微信自动化进程（设备层 + 后端客户端）
vendor/wechat_bot/  微信 UI 自动化核心（收发逻辑，不改）
tests/              pytest 用例
data/               运行时数据：数据库、日志、访问口令、入库文件（不进版本库）
```

## 环境要求

| 组件     | 要求                 | 说明                                 |
| ------ | ------------------ | ---------------------------------- |
| 系统     | Windows 10 / 11    | 依赖 Win32 窗口操作和截图                   |
| 后端     | Python 3.11+       | 一个独立虚拟环境即可                         |
| worker | Python 3.11 / 3.12 | `rapidocr_onnxruntime` 限制，必须单独一个环境 |
| 前端     | Node.js 18+        | 只在构建时需要                            |
| 微信     | 电脑版，已登录            | 运行时窗口需保持存在                         |

## 快速开始

### 1. 后端

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

### 2. worker 环境（单独一个，别和后端混用）

```powershell
conda create -n wechat_bot python=3.11 -y
conda activate wechat_bot
pip install -r vendor\wechat_bot\requirements.txt
```

把 `.env` 里的 `WORKER_PYTHON` 指向上面的解释器，例如：

```ini
WORKER_PYTHON=D:\pycharm\condavenv\wechat_bot\python.exe
```

用 bat 启动时也可以临时覆盖：`set WECHAT_PYTHON=D:\你的环境\python.exe`。

### 3. 前端

```powershell
cd frontend
npm install
npm run build
```

### 4. 启动

- **一键启动**：双击 `一键启动.bat`（后端已在跑就只拉起微信脚本，已在线则跳过）
- **只开控制台**：`启动控制台.bat`
- **只开微信脚本**：`启动微信助手.bat`，或在网页右上角点「启动脚本」
- **全部停止**：`停止.bat`

打开 <http://127.0.0.1:8787>。

### 5. 首次访问

控制台所有接口都要访问口令。口令优先级：`.env` 的 `ACCESS_TOKEN` > `data/access_token.txt` > 首次启动自动生成的 32 位随机串。首次打开页面时把 `data/access_token.txt` 里的内容粘进去即可。

## 配置

配置分两层：**基础设施**在 `.env`，**业务配置**在控制台（按微信账号存库，切换账号自动切换）。

### .env 常用项

| 变量                                                         | 默认   | 说明                           |
| ---------------------------------------------------------- | ---- | ---------------------------- |
| `ACCESS_TOKEN`                                             | 自动生成 | 控制台访问口令                      |
| `LLM_API_BASE` / `LLM_API_KEY` / `LLM_MODEL`               | 空    | 留空则读控制台里保存的模型配置              |
| `LLM_TIMEOUT_SECONDS`                                      | 45   | 单次模型调用超时                     |
| `AGENT_BUDGET_SECONDS`                                     | 80   | 整条回复链总预算                     |
| `WORKER_TIMEOUT_SECONDS`                                   | 100  | worker 等后端的时间，必须大于上面两项       |
| `HISTORY_WINDOW`                                           | 20   | 给模型的最近原文条数，超过触发记忆压缩          |
| `EMBEDDING_PROVIDER` / `_API_BASE` / `_API_KEY` / `_MODEL` | 空    | 留空则退化为纯关键词检索                 |
| `WORKER_PYTHON`                                            | —    | 微信脚本用的 Python 3.11 解释器       |
| `CLAWBOT_ENABLED`                                          | true | 是否启用手机 clawbot（文件入库 / 转本人通知） |

完整清单见 `.env.example`，每一项都有注释。

### 控制台可配（按账号隔离）

- 身份提示词、转人工提示词、场景提示词、检索提示词、质检提示词（默认是通用版，可整体替换为人设）
- 每个好友的专属人设
- 白名单 / 黑名单、转本人开关
- 回复延迟区间、每小时发送上限、扫描间隔、前台常驻
- 图片识别、语音转文字开关
- 知识库开关、`top_k`、上下文长度、向量相似度阈值
- 模型 API 地址 / Key / 模型名 / 温度

### 提示词

- 身份提示词、转人工提示词、场景提示词、检索提示词、质检提示词都可以在控制台改，按账号隔离，修改立即生效
- 代码里只保留一套通用默认值（`backend/app/services/wechat_config.py` 的 `DEFAULT_CONFIG`），字段为空时才使用；已经保存过配置的账号不受默认值变更影响
- 每个好友还可以单独配专属人设，用于区分熟人和新客户

### 提示词写法（检索）

检索提示词里要求模型输出 `search_queries` 数组：一条消息问了几件事就拆成几条，每条只查一件事，并把「这个 / 那个」补全成具体名称或编号，最多 3 条。例如「A 商品有货吗、100 件什么价、能不能开发票」会拆成库存、价格、发票三条分别召回，再统一做 RRF 融合。

## 控制台页面

| 页面  | 用途                                                      |
| --- | ------------------------------------------------------- |
| 大盘  | 微信脚本在线状态、模型与向量服务健康度、消息量、知识库与转本人概况、异常告警                  |
| 知识库 | 上传文件 / 写笔记、查看全文、就地编辑（保存后重新切片向量化并立即生效）、启停、检索测试、重建索引、入库日志 |
| 会话  | 会话列表与聊天记录、常驻记忆人工修正、事件记忆查看与删除、单好友开关自动回复                  |
| 转本人 | 待处理 / 已处理记录、重发通知、解除黑名单恢复自动回复                            |
| 调试  | 沙盒预演（跑线上同一条决策图，不出副作用）、实时日志                              |
| 设置  | 模型与人设、转本人通道、clawbot 扫码登录、微信与 AI 行为参数、离屏开关               |

## 接口

所有 `/api` 路由要求 `X-Auth-Token` 或 `Authorization: Bearer <token>`，仅 `/api/health` 与 OPTIONS 预检免鉴权。

- `POST /api/wechat/reply` — worker 调用的回复决策入口
- `GET /api/status` — 运行状态与告警
- `POST /api/wechat/preview` — 沙盒预演
- `GET|PUT /api/settings/wechat` — 账号配置读写
- `GET /api/knowledge/documents`、`PUT /api/knowledge/documents/{id}` — 知识库
- `POST /api/knowledge/search` — 检索测试
- `GET /api/conversations`、`PUT /api/conversations/{id}/memory` — 会话与记忆
- `GET /api/escalations`、`POST /api/escalations/{id}/notify` — 转本人
- `POST /api/worker/start`、`POST /api/worker/stop` — 启停微信脚本

## 测试与代码检查

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q      # 单元 + 接口 + 流程测试
.\.venv\Scripts\python.exe -m ruff check backend worker tests
cd frontend; npm run lint; npm run build
```

GitHub Actions 在 push 和 PR 时自动跑 ruff、pytest、前端 lint 与构建。测试全部重定向到临时目录，不会碰真实数据库和微信配置。

## 安全与风控说明

- **口令**：控制台只监听 `127.0.0.1`，并额外要求访问口令，避免同机其它程序直接调接口
- **密钥**：模型 Key 存在 `.env` 和 `vendor/wechat_bot/wechat_config_dev.json`，均为明文，注意别提交、别外发
- **风控参数**：行为参数比代码实现更影响账号安全。建议回复延迟 30~120 秒、每小时 20~30 条、开启白名单只回复指定好友；`foreground_only` 开启后微信不在前台就不发送
- **账号切换**：先在控制台停脚本，切账号，再启动，避免数据串号
- **转本人副作用**：转本人会立即把该好友加入黑名单并静默；通知发送失败会自动补发，但仍建议每天看一眼「转本人」页面

## 已知限制

- 知识库没有对应内容时，默认转本人而不是先反问客户（可在转人工提示词里调整优先级）
- `docx` 解析只读段落，不读表格；价格表建议用 csv / txt
- 强依赖微信窗口的稳定布局，改字号、换主题、窗口过小时 OCR 识别率会下降
- 模型故障期间消息不会被回复，但也不会拉黑客户
- 语音转文字依赖微信原生右键菜单，离屏模式下可能受限
- 目前没有前端自动化测试

## 📄 开源许可证 (License)

本项目基于 GNU Affero General Public License v3.0 (AGPL-3.0) 许可协议开源。
