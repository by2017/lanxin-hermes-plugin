# 蓝信机器人详细安装指南

## 前置条件

- Python 3.10+
- 蓝信开放平台应用（需申请 AppId 和 AppSecret）
- AI API Key（MiMo / DeepSeek / OpenAI 等）

## 方式1：Hermes 插件

### 安装

```bash
# 1. 复制插件到 Hermes 插件目录
cp -r hermes-plugin/ ~/.hermes/plugins/lanxin/

# 2. 配置环境变量
cat >> ~/.hermes/.env << 'EOF'
LANXIN_APP_ID=your_app_id
LANXIN_APP_SECRET=your_a...n
EOF

# 3. 启用插件
hermes plugins enable lanxin-hermes-plugins

# 4. 重启网关
hermes gateway restart
```

### 验证

```bash
# 检查插件状态
hermes plugins list | grep lanxin

# 查看日志
tail -f ~/.hermes/logs/gateway.log | grep lanxin
```

## 方式2：独立部署

### 安装

```bash
cd standalone/
pip install -r requirements.txt
cp .env.example .env
vim .env  # 填入配置
```

### 运行

```bash
# 前台运行
python bot.py

# systemd 服务（推荐）
cat > ~/.config/systemd/user/lanxin-bot.service << 'EOF'
[Unit]
Description=Lanxin Bot
After=network.target

[Service]
Type=simple
WorkingDirectory=/path/to/standalone
ExecStart=/usr/bin/python3 bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable lanxin-bot
systemctl --user start lanxin-bot
```

## 蓝信后台配置

1. 登录蓝信开放平台
2. 进入应用管理 → 消息订阅
3. 配置回调地址：`http://你的服务器:8805/callback`
4. 选择订阅事件：`message`（消息接收）
5. 保存并验证

## 常见问题

### Q: 回调验证失败
A: 检查 AES_KEY 和 SIGN_TOKEN 是否与蓝信后台一致

### Q: AI 不回复
A: 检查 AI_API_KEY 是否有效，查看日志 `/tmp/lanxin-bot.log`

### Q: 群聊不回复
A: 检查蓝信后台是否开启了群聊消息订阅

### Q: 多轮对话不生效
A: 多轮对话使用内存存储，重启服务会清空
