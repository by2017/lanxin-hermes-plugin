# 🤖 Lanxin Bot for Hermes Agent

蓝信（Lanxin/Hygon IM）平台适配器，支持 Hermes Agent 集成。

## 架构

```
┌──────────┐    HTTP回调     ┌──────────────┐    Hermes API    ┌──────────────┐
│  蓝信App  │ ───────────→ │  Lanxin Bot   │ ─────────────→ │ Hermes Agent │
│ (用户)    │ ←─────────── │  (FastAPI)    │ ←───────────── │  (AI大脑)    │
└──────────┘    蓝信API回复  └──────────────┘    AI回复        └──────────────┘
```

## 快速开始

### 方式1：Hermes 插件（推荐）

```bash
# 1. 复制插件到 Hermes 插件目录
cp -r hermes-plugin/ ~/.hermes/plugins/lanxin/

# 2. 配置环境变量
cat >> ~/.hermes/.env << 'EOF'
LANXIN_APP_ID=your_app_id
LANXIN_APP_SECRET=your_a...n
# 3. 启用插件
hermes plugins enable lanxin-platform

# 4. 重启网关
hermes gateway restart
```

### 方式2：独立部署

```bash
cd standalone/
pip install -r requirements.txt
cp .env.example .env
vim .env  # 填入配置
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
│   ├── bot.py              # 机器人主程序
│   ├── requirements.txt
│   └── .env.example
├── docs/
│   ├── setup.md            # 安装指南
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
| `LANXIN_BOT_PORT` | | 回调监听端口 (默认 8805) |
| `LANXIN_ALLOWED_USERS` | | 允许的用户ID (逗号分隔) |

## 提交到 Hermes 项目

### 方式1：作为插件提交（推荐）

```bash
# 1. Fork Hermes 仓库
gh repo fork nousresearch/hermes-agent

# 2. 创建插件目录
mkdir -p plugins/platforms/lanxin/

# 3. 复制插件文件
cp hermes-plugin/* plugins/platforms/lanxin/

# 4. 创建 PR
gh pr create --title "feat: add lanxin platform adapter" --body "..."
```

### 方式2：作为内置适配器提交

如果要作为内置适配器（像 Telegram、Discord 一样），需要：

1. 将 `adapter.py` 放到 `gateway/platforms/lanxin.py`
2. 在 `gateway/config.py` 添加 `LANXIN` 到 `Platform` 枚举
3. 更新 `gateway/platforms/__init__.py`
4. 添加测试到 `tests/gateway/platforms/`
5. 更新文档

## 功能特性

- ✅ AES-256-CBC 消息加密/解密
- ✅ HMAC-SHA256 签名验证
- ✅ 多轮对话（内存存储）
- ✅ 私聊 + 群聊支持
- ✅ 用户白名单
- ✅ `/clear` 命令清除历史
- ✅ 健康检查端点
- ✅ 错误处理和日志

## License

MIT
