# iCandy Auto Tools (iCandy 自动化工具集)

`icandy-auto-tools` 是一个基于 Python 的综合性自动化内容创作与营销分发工具集。项目旨在通过 AI 技术（LLM、Stable Diffusion、Qwen3-TTS）实现内容生成的全链路自动化，并集成 Web UI、异步任务处理（Celery）及多平台通知系统，显著提升内容生产效率。

## 🚀 核心功能与特性

### 1. 题目与内容自动化生成 (Quiz Automation)
*   **智能题目创作**：集成多种大模型（Gemini, 豆包等），支持批量生成 Quiz 题库。
*   **人工审核流 (`/quiz_review`)**：
    *   可视化审核界面，支持在线编辑 Prompt 及题目内容。
    *   支持批量通过、批量丢弃、批量重新生成（Anti-Shake 防抖保护）。
*   **任务级联生成**：题目审核通过后，自动触发配图、首图、背景图的 SD 生成任务并自动入库。

### 2. 语音合成工作台 (TTS Console - New!)
*   **全功能控制台 (`/tts_console`)**：内置播放器、历史记录管理及音色库。
*   **Qwen3-TTS 深度集成**：支持 1.7B 高性能语音模型。
*   **三大创作模式**：
    *   **精品预设 (Custom)**：使用高质量内置发音人（如 Vivian）。
    *   **音色克隆 (Clone)**：上传一段 5-10 秒音频，实现 1:1 音色复刻。
    *   **文生音色 (Design)**：通过自然语言描述音色特征（如“雄厚的中年男人声音”）。
*   **音色库管理**：支持保存、收藏、重命名云端音色，通过 WebDAV 实现音色跨环境同步。

### 3. AI 图像生成与代理
*   **Stable Diffusion 集成**：支持自动化及手动触发图片生成任务。
*   **图片审查平台 (`/`)**：瀑布流展示生成图片，支持组别管理及一键审核通过。
*   **内网镜像代理**：通过 `/api/proxy/image/` 实现对 WebDAV/OSS 图片的安全代理访问。

### 4. 自动化营销与分发
*   **快手达人分发**：自动化创建快手达人营销计划。
*   **动态 Payload 构建**：支持通过 JSON 模板动态注入业务参数与 Cookie。

### 5. 系统架构与监控
*   **服务状态感知**：仪表盘实时显示 ComfyUI、LLM、TTS 引擎的在线/离线状态。
*   **多层异步架构**：Flask 响应前端，Celery + Redis 处理耗时任务（如图像/语音合成）。
*   **全场景通知**：飞书 (Lark) 机器人实时推送任务进度、收入报表及异常警报。

## 📂 项目结构

```text
├── src/
│   ├── api/                    # 第三方服务客户端 (LLM, SD, OSS, Lark, etc.)
│   ├── core/                   # 核心基础组件 (Logger, WebDAV Helper)
│   ├── services/
│   │   ├── icandy/             # 主 Web 服务 (Flask)
│   │   │   ├── routes/         # 蓝图化路由 (quiz, image, tts, distribution)
│   │   │   ├── templates/      # 响应式前端模板
│   │   │   ├── static/         # CSS/JS 资源
│   │   │   ├── tasks.py        # Celery 异步任务定义
│   │   │   └── app.py          # Flask 应用工厂
│   │   └── tts_runner/         # 独立 TTS 微服务 (FastAPI)
│   │       └── server.py       # Qwen3-TTS 推理服务端
│   ├── utils/                  # 工具函数 (Snowflake ID, Quiz Tools)
│   └── main.py                 # (Optional) 入口脚本
├── scripts/                    # 运维与基础业务运行脚本
├── deploy/                     # Docker & CI/CD 配置
└── k8s/                        # Kubernetes 编排文件
```

## 🛠️ 环境要求

- **Python**: 3.9+
- **Redis**: 必需（作为 Celery Broker 与 API 频率控制）
- **MySQL**: 必需（业务数据持久化）
- **FFmpeg**: 必需（用于 TTS 音频转码及格式转换）
- **GPU (可选)**：运行 `tts_runner` 建议至少 8GB 显存。

## 📦 部署指南

### 1. 安装依赖
```bash
git clone [repository_url]
cd icandy-auto-tools
pip install -r requirements.txt
```

### 2. 配置文件
在 `src/config/.env` 中按需配置：
```env
# 核心秘钥与并发配置
FLASK_PORT=5001
CELERY_WORKER_CONCURRENCY=4

# 语音合成服务端
QWEN3_TTS_API_URL=http://localhost:8000
QWEN3_TTS_BASE_MODEL_ID=Qwen/Qwen3-TTS-12Hz-1.7B

# 存储配置
WEBDAV_URL=http://your-webdav-host/dav
WEBDAV_USER=admin
WEBDAV_PASSWORD=your-password
```

### 3. 启动服务

**Step 1: 启动 TTS 推理引擎 (独立显存管理)**
```bash
# 启动 FastAPI 微服务
python src/services/tts_runner/server.py
```

**Step 2: 启动主 Web 服务**
```bash
python src/services/icandy/app.py
```

**Step 3: 启动 Celery 异步工人族**
```bash
celery -A src.services.icandy.app.celery_app worker --loglevel=info -Q celery,qwen3_tts
```

## 🔌 API & 页面概览

### 核心页面
| 路径 | 描述 |
|------|------|
| `/` | 图像生成审核平台 |
| `/quiz_review` | Quiz 题目审核与编辑台 |
| `/tts_console` | 语音合成与音色管理控制台 |

### 核心 API
| 路径 | 方法 | 功能 |
|------|------|------|
| `/api/action` | `POST` | 通用指令总线 (支持 `generate_quiz`, `tts_generate`) |
| `/api/task/<id>` | `GET` | 查询异步任务执行状态 |
| `/api/tts/voices` | `GET/POST` | 音色库管理 |
| `/api/tts/history` | `GET/DELETE` | 合成历史管理 |
| `/api/proxy/image/*` | `GET` | 资源中转代理 |

## 📐 技术架构图 (Infrastructure)

```mermaid
graph TD
    User((User)) --> WebUI[Flask Web UI]
    WebUI --> API[Flask API Routes]
    API --> MySQL[(MySQL DB)]
    API --> Redis[(Redis Queue)]
    Redis --> Worker[Celery Worker]
    Worker --> LLM[LLM API: Gemini/Doubao]
    Worker --> SD[Stable Diffusion API]
    Worker --> TTS[FastAPI TTS Service]
    TTS --> Qwen3[Qwen3-TTS 1.7B Model]
    Worker --> WebDAV[WebDAV Storage]
    WebUI --> Proxy[Image/Audio Proxy]
    Proxy --> WebDAV
```

## 📝 许可证
[MIT License]
