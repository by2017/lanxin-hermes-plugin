# 🤖 Lanxin Bot for Hermes Agent

蓝信（Lanxin/Hygon IM）智能机器人，支持 Hermes Agent 集成。

## 架构

```
┌──────────┐    HTTP回调     ┌──────────────┐    Hermes API    ┌──────────────┐
│  蓝信App  │ ───────────→ │  Lanxin Bot   │ ─────────────→ │ Hermes Agent │
│ (用户)    │ ←─────────── │  (FastAPI)    │ ←───────────── │  (AI大脑)    │
└──────────┘    蓝信API回复  └──────────────┘    AI回复        └──────────────┘
```

## 两种使用模式

### 模式1：Hermes 插件（推荐）

将蓝信作为 Hermes Agent 的一个平台适配器，与 Telegram、飞书、微信等并列。

```bash
# 1. 安装插件
cp -r hermes-plugin/ ~/.hermes/plugins/lanxin/

# 2. 配置环境变量
cat >> ~/.hermes/.env << 'EOF'
LANXIN_APP_ID=your_app_id
LANXIN_APP_SECRET=your_app_secret
LANXIN_API_GW=your_api_gateway_url
LANXIN_AES_KEY=your_base64_aes_key
LANXIN_SIGN_TOKEN=your_sign_token
EOF

# 3. 启用插件
hermes plugins enable lanxin-hermes-plugins

# 4. 重启网关
hermes gateway restart
```

### 模式2：独立部署

不依赖 Hermes，独立运行蓝信机器人。

```bash
# 1. 安装依赖
cd standalone/
pip install -r requirements.txt

# 2. 配置
cp .env.example .env
vim .env  # 填入蓝信配置和AI API Key

# 3. 运行
python bot.py
```

## 项目结构

```
lanxin-hermes/
├── hermes-plugin/          # Hermes 插件
│   ├── plugin.yaml         # 插件元数据
│   ├── adapter.py          # 平台适配器
│   └── __init__.py         # 入口
├── standalone/             # 独立部署
│   ├── bot.py              # 蓝信机器人主程序
│   ├── requirements.txt    # Python 依赖
│   └── .env.example        # 配置模板
├── docs/
│   ├── setup.md            # 详细安装指南
│   ├── api.md              # API 文档
│   └── security.md         # 安全说明
├── LICENSE
└── README.md
```

## 环境变量

| 变量 | 必填 | 说明 |
|------|:---:|------|
| `LANXIN_APP_ID` | ✅ | 蓝信应用 AppId |
| `LANXIN_APP_SECRET` | ✅ | 蓝信应用 AppSecret |
| `LANXIN_API_GW` | ✅ | 蓝信 API 网关地址 |
| `LANXIN_AES_KEY` | ✅ | 回调 AES 解密密钥 (Base64) |
| `LANXIN_SIGN_TOKEN` | ✅ | 回调签名验证令牌 |
| `AI_API_KEY` | ✅ | AI 模型 API Key |
| `AI_BASE_URL` | | AI API 地址（默认小米 MiMo） |
| `AI_MODEL` | | 模型名称（默认 mimo-v2.5-pro） |

## 安全说明

- 🔐 回调消息使用 AES-256-CBC 加密，服务端解密
- 🔏 回调请求使用 HMAC-SHA256 签名验证
- 🚫 不存储用户消息到磁盘（仅内存多轮对话）
- 📝 日志中不记录敏感信息（密钥、Token）

## License

MIT
