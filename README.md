# Chat Service

Chat Service 是基于 Django REST Framework 的智能问答服务，支持网页端和小程序创建会话、发送文字或图片、停止生成和重试消息。服务通过 SSE 实时返回回答，并通过 Celery 异步处理内容检测、笔记生成和错题归档等任务。

## OpenClaw 多网关部署

**OpenClaw 采用多网关架构，部署在阿里云轻应用上。** Chat Service 通过 OpenClaw 处理考研规划对话。[openclaw/](openclaw/) 下的 `openclaw-1` 至 `openclaw-6` 分别对应六个网关实例，`shared/` 存放共享文件。

- **首次发送考研规划消息时**，服务从已启用且未满的网关中选择负载最低的实例，为用户分配 Agent，并保存用户、网关和 Agent 的绑定关系。
- **计算网关负载时**，服务将近 10 分钟内活跃的 Agent 数与正在分配或恢复的 Agent 数相加。负载相同时，优先选择已占用名额较少的网关，再按网关 ID 升序选择。
- **处理后续请求时**，服务根据用户的有效绑定查找网关地址，复用已分配的 Agent。同一用户新建考研规划会话时也使用该绑定。
- `OPENCLAW_AGENT_NUM_PER_GATEWAY` 控制每个网关可分配的 Agent 数，默认值为 150。六个网关全部启用且使用默认配置时，总容量为 900 个 Agent。

网关地址和启用状态由 `zz_pro_openclaw_gateway` 表管理，用户绑定关系存储在 `zz_pro_openclaw_gateway_agent` 表。实现见 [Agent 分配服务](ai_application/zhizhou_pro/services/openclaw_agent_lifecycle_service.py) 和 [网关路由服务](ai_application/zhizhou_pro/services/openclaw_gateway_service.py)。

> `openclaw/` 包含身份配置、会话记录和运行数据。提交或分享文件前请先脱敏。

## HTTP 接口

所有接口均使用 `POST`，请求体为 JSON，路径末尾不加斜杠。

| 路径 | 请求与响应 |
| --- | --- |
| `/web_api/zhizhou_pro/dayi/conversation_add` | 创建会话并返回 `conversation_id`。传入 `is_guihua_chat: true` 可创建考研规划会话。 |
| `/web_api/zhizhou_pro/stream/dayi/chat` | 传入 `conversation_id`，并提供 `query` 或 `images`。成功生成时返回 SSE 流，校验失败等情况返回 JSON。 |
| `/web_api/zhizhou_pro/stream/dayi/message_stop` | 传入 `message_id`，标记消息已停止并写入 Redis 停止标记。 |
| `/web_api/zhizhou_pro/stream/dayi/message_retry` | 传入 `message_id` 重试并接收 SSE 流。省略 `task_id` 时服务按消息查找最近的关联任务。 |

网页端通过 `web-token` 请求头传递 JWT。小程序请求由可信接入网关验证身份后，设置 `X-Client-Source: mp` 和 `X-Miniapp-User-Info`。后者是经 Base64 编码的用户信息 JSON。接入网关应覆盖来自外部客户端的同名请求头。

接口定义见 [urls.py](ai_application/zhizhou_pro/web_api/urls.py)，字段和校验规则见 [validators.py](ai_application/zhizhou_pro/web_api/validators.py)。

## 安装与测试

使用 Python 3.10，在项目根目录执行以下命令。

```sh
python3.10 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cd ai_application
python manage.py check --settings=ai_application.test_settings
python manage.py test zhizhou_pro.tests --settings=ai_application.test_settings
```

离线测试跳过 Nacos，使用内存 SQLite、内存缓存和内存消息队列。接口测试模拟模型调用和异步扫描。

## 运行配置

服务通过 `SERVER_ADDRESSES` 和 `SERVER_NAMESPACE` 连接 Nacos，读取 `YANTU` 分组下的 `AI_APPLICATION` 配置。启动前检查 `ENVIRONMENT`、`DEBUG` 和允许访问的域名。配置项见 [settings.py](ai_application/ai_application/settings.py)。

| 组件 | 配置与用途 |
| --- | --- |
| MySQL | 准备业务表及 Agent、提示词、模型和计费配置数据。模型定义位于 `zhizhou_pro/models/`、`app/models/` 和 `openmaic_classroom/models.py`。 |
| Redis | 配置 `CACHE_REDIS_DEFAULT` 和 `CACHE_REDIS_SESSIONS`，支持停止标记、登录续期和限流。 |
| Celery | 配置 `CELERY_BROKER_URL` 和 `CELERY_RESULT_BACKEND`。使用共享消息代理时，确保消费者只监听其支持的任务队列。 |
| OpenClaw | 配置 `OPENCLAW_TOKEN`、`OPENCLAW_MAX_CONTEXT_TOKENS` 和单网关容量，确认已启用的网关地址可达。 |
| 反向代理 | 为 SSE 路径关闭响应缓冲，确保客户端能及时收到消息和心跳。 |

## 启动服务

在包含 `manage.py` 的 `ai_application/` 目录下启动本地开发服务器。

```sh
python manage.py runserver 127.0.0.1:8000
```

使用独立消息代理时，在另一个终端激活虚拟环境，进入同一目录并启动 Celery Worker。

```sh
celery -A ai_application worker -Q colearn_task,message_task,celery -l INFO
```
