# API 文档

## 端点列表

### GET /
服务状态

**响应**
```json
{"service": "lanxin-bot", "status": "running"}
```

### GET /health
健康检查

**响应**
```json
{"status": "ok", "timestamp": "2026-06-22T10:00:00"}
```

### GET /callback
蓝信回调验证（challenge）

**参数**
- `challenge`: 验证字符串

**响应**
返回 challenge 原文

### POST /callback
蓝信消息回调

**请求体**
```json
{
  "data": "AES加密的消息",
  "signature": "HMAC签名",
  "timestamp": "时间戳",
  "nonce": "随机字符串"
}
```

**响应**
```json
{"errCode": 0, "msg": "ok"}
```

### GET /api/v1/status
服务状态详情

**响应**
```json
{
  "status": "running",
  "hermes_mode": false,
  "providers": ["MiMo"],
  "active_sessions": 5
}
```

### GET /api/v1/history/{session_id}
获取会话历史

**参数**
- `session_id`: 会话ID（如 `private:user123`）

**响应**
```json
{
  "session_id": "private:user123",
  "messages": [
    {"role": "user", "content": "你好"},
    {"role": "assistant", "content": "你好！有什么可以帮你的？"}
  ]
}
```

### POST /api/v1/history/{session_id}/clear
清除会话历史

**响应**
```json
{"status": "cleared"}
```

## 特殊命令

### /clear
用户发送 `/clear` 可清除自己的对话历史

## 会话ID格式

- 私聊：`private:{user_id}`
- 群聊：`group:{group_id}:{sender_id}`

## 错误码

| errCode | 说明 |
|---------|------|
| 0 | 成功 |
| 401 | 签名验证失败 |
| 500 | 服务器内部错误 |
