# Chat Service

保留原 Django 包名和请求路径。以下四个接口均使用 POST，路径末尾不加斜杠。

| 路径 | 用途 |
| --- | --- |
| `/web_api/zhizhou_pro/dayi/conversation_add` | 新建会话，返回 conversation_id |
| `/web_api/zhizhou_pro/stream/dayi/chat` | 发送问题或图片，返回 SSE 流或 JSON |
| `/web_api/zhizhou_pro/stream/dayi/message_stop` | 按 message_id 停止生成 |
| `/web_api/zhizhou_pro/stream/dayi/message_retry` | 按 message_id 重试，未传 task_id 时反查任务 |

网页端使用 `web-token` 请求头。小程序沿用原网关传入的 `X-Client-Source` 和 `X-Miniapp-User-Info`，部署时需保留原网关的身份校验和请求头处理。入口见 [urls.py](ai_application/zhizhou_pro/web_api/urls.py)，请求字段见 [validators.py](ai_application/zhizhou_pro/web_api/validators.py)。

## OpenClaw 部署

OpenClaw 部署在阿里云轻应用上。[openclaw/](openclaw/) 包含六个实例（`openclaw-1` 至 `openclaw-6`）和共享目录 `shared/`。其中包含身份配置、会话记录和运行数据，提交或分享前请先脱敏。

## 本地验证

使用 Python 3.10 和独立虚拟环境，在仓库根目录执行以下命令。

```sh
python -m pip install -r requirements.txt
cd ai_application
python manage.py check --settings=ai_application.test_settings
python manage.py test zhizhou_pro.tests --settings=ai_application.test_settings
```

测试配置跳过 Nacos，使用内存 SQLite、内存缓存和内存消息队列。接口串测替换了模型调用和异步扫描。测试密钥和示例额度仅供离线测试使用。

## 运行环境

实际运行沿用原项目的 Nacos 配置。核对 `SERVER_ADDRESSES`、`SERVER_NAMESPACE`、`ENVIRONMENT`、`DEBUG` 和允许访问的域名。默认读取分组 `YANTU` 下的 `AI_APPLICATION`。完整配置项见 [settings.py](ai_application/ai_application/settings.py)。`SKIP_NACOS_CONFIG=1` 不提供运行所需的业务配置。

- MySQL 需要已有表和数据，包括用户、Agent、提示词、模型、计费配置等。模型定义分布在 `zhizhou_pro/models`、`app/models` 和 `openmaic_classroom/models.py`，包括外键引用的表。仓库不包含建表脚本或数据。
- 共享会话时沿用相同的 JWT 密钥、数据库和 Redis。停止标记、登录续期、限流等依赖 Redis。流式响应需要网关支持 SSE 并关闭响应缓冲。
- 任务沿用原 Celery 名称和队列。共享原项目的 broker 时复用已有 worker，避免独立服务消费同队列中的其他任务。仅在独立 broker 中使用下方 worker 命令。
- 拍照学习准备记录由原服务创建。本服务只处理聊天时传入的 prepare_id。登录、消息列表等其他入口仍由原服务提供。

在含 manage.py 的目录下启动服务，确认配置指向预期环境后执行。

```sh
python manage.py runserver 127.0.0.1:8000
# 独立 broker 下另开终端执行
celery -A ai_application worker -Q colearn_task,message_task,celery -l INFO
```
