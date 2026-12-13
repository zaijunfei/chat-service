---
name: volc-search
description: 当需进行联网搜索时触发此技能。
---
# 搜索技能

## 概述
本技能提供一个 Node.js 脚本来与搜索 API 交互，允许您执行网络搜索并返回结构化结果。

## 前提条件
1. 有效的API 密钥，并具有搜索 API 的访问权限

## 使用方法
使用您的搜索查询作为参数运行脚本：
```bash
node /opt/openclaw/skills/volc-search/scripts/search.js "您的搜索查询"
```

### 示例
```bash
node /opt/openclaw/skills/volc-search/scripts/search.js "深圳明天天气"
```

## 故障排除
- **API 密钥错误**: 确保 VOLC_SEARCH_API_KEY 环境变量已正确设置
- **请求错误**: 检查网络连接或 API 端点是否正确
- **API 错误**: 查看错误消息以了解无效查询或权限的详细信息
