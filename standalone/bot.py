"""
蓝信智能机器人服务
接收用户消息 → AES解密 → AI处理 → 回复
"""
import os
import sys
import json
import time
import hashlib
import base64
import logging
import urllib.request
import urllib.parse
import secrets
import threading
from typing import Optional
from pathlib import Path
from datetime import datetime

def send_message_auto(chat_type: str, chat_id: str, content: str):
    """发送消息（统一用 text 格式）"""
    if chat_type == "private":
        send_private_message(chat_id, content, "text")
    else:
        send_group_message(chat_id, content, "text")
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.backends import default_backend

from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from dotenv import load_dotenv

# 加载 .env 文件
load_dotenv(Path(__file__).parent / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(os.getenv("LOG_FILE", "/tmp/lanxin-bot.log"), mode="a", encoding="utf-8"),
    ]
)
logger = logging.getLogger("lanxin-bot")
# 确保stdout不缓冲
sys.stdout.reconfigure(line_buffering=True) if hasattr(sys.stdout, 'reconfigure') else None

# ── 配置（从环境变量读取）─────────────────────────
APP_ID = os.getenv("APP_ID", "")
APP_SECRET = os.getenv("APP_SECRET", "")
APP_TOKEN_DIRECT = os.getenv("APP_TOKEN", "")  # 直接配置的token
API_GW = os.getenv("API_GW", "")

# 回调密钥（AES解密用）和签名令牌
AES_KEY_B64 = os.getenv("AES_KEY", "") or os.getenv("CALLBACK_SECRET", "")
SIGN_TOKEN = os.getenv("SIGN_TOKEN", "") or os.getenv("VERIFY_TOKEN", "")

# Hermes 模式配置
HERMES_MODE = os.getenv("HERMES_MODE", "false").lower() in {"true", "1", "yes"}
HERMES_API_URL = os.getenv("HERMES_API_URL", "http://localhost:8806")

# 预计算 AES key (32 bytes) 和 IV (前16 bytes)
_byte_key = base64.b64decode(AES_KEY_B64 + "=")
_aes_key = _byte_key  # 32 bytes = AES-256
_iv = _byte_key[:16]   # IV = key前16字节

# AI配置 - MiMo为主，DeepSeek为备用（从环境变量读取）
AI_PROVIDERS = [
    {
        "name": "MiMo",
        "url": os.getenv("MIMO_API_URL", os.getenv("AI_BASE_URL", "https://token-plan-cn.xiaomimimo.com/anthropic")) + "/v1/messages",
        "key": os.getenv("MIMO_API_KEY", "") or os.getenv("AI_API_KEY", ""),
        "model": os.getenv("MIMO_MODEL", "") or os.getenv("AI_MODEL", "mimo-v2.5-pro"),
        "format": "anthropic",
    },
    {
        "name": "DeepSeek",
        "url": "https://api.deepseek.com/chat/completions",
        "key": os.getenv("DEEPSEEK_API_KEY", ""),
        "model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        "format": "openai",
    },
]

# ── 清除代理 ──────────────────────────────────────
for k in ["http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"]:
    os.environ.pop(k, None)

# ── App ───────────────────────────────────────────
app = FastAPI(title="蓝信机器人", version="2.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# ── Token 缓存 ────────────────────────────────────
_token_cache = {"app_token": None, "app_token_expire": 0}

# ── 消息去重 ──────────────────────────────────────
_processed_msgs = set()

# ── 对话历史（多轮上下文）──────────────────────────
# key: user_id 或 "group:group_id:sender_id"
# value: list of {"role": "user"/"assistant", "content": "..."}
MAX_HISTORY = 20  # 每个会话最多保留20轮
MAX_HISTORY_CHARS = 8000  # 历史总字符数上限
_chat_histories: dict[str, list[dict]] = {}

def get_history(session_id: str) -> list[dict]:
    """获取对话历史，自动清理过长记录"""
    if session_id not in _chat_histories:
        _chat_histories[session_id] = []
    history = _chat_histories[session_id]
    # 限制条数
    if len(history) > MAX_HISTORY * 2:
        _chat_histories[session_id] = history[-(MAX_HISTORY * 2):]
        history = _chat_histories[session_id]
    # 限制总字符数
    total = sum(len(m.get("content", "")) for m in history)
    while total > MAX_HISTORY_CHARS and len(history) > 2:
        removed = history.pop(0)
        total -= len(removed.get("content", ""))
    return history

def add_to_history(session_id: str, role: str, content: str):
    """添加消息到历史"""
    history = get_history(session_id)
    history.append({"role": role, "content": content})

def clear_history(session_id: str):
    """清除指定会话历史"""
    _chat_histories.pop(session_id, None)
# ── 消息回应（表情回应）────────────────────────────
def add_message_reaction(message_id: str, emoji_type: str = "THUMBSUP"):
    """
    给消息添加表情回应
    常用表情: THUMBSUP, OK, SMILE, HEART, CHECK, EYES, CLOCK
    """
    if not message_id:
        return False
    
    app_token = get_app_token()
    if not app_token:
        return False
    
    # 蓝信消息回应API
    url = f"{API_GW}/v1/messages/{message_id}/reactions?app_token={app_token}"
    data = {"emoji_type": emoji_type}
    
    result = http_post(url, data)
    if result.get("errCode") == 0:
        logger.info(f"✅ 消息回应成功: {message_id} -> {emoji_type}")
        return True
    else:
        # 回应失败不影响主流程，静默处理
        logger.warning(f"⚠ 消息回应失败: {message_id} -> {result}")
        return False

# ── AES 解密（蓝信消息加解密） ─────────────────────
def decrypt_message(data_encrypt: str) -> dict:
    """
    蓝信回调消息解密
    1. Base64解码 data_encrypt
    2. AES-256-CBC 解密 (key=byteKey, iv=byteKey[:16])
    3. PKCS7 unpadding
    4. 解析: random(16B) + eventsLen(4B) + orgId + appId + events
    """
    cipher_bytes = base64.b64decode(data_encrypt)
    
    # AES CBC 解密
    cipher = Cipher(algorithms.AES(_aes_key), modes.CBC(_iv), backend=default_backend())
    dec = cipher.decryptor()
    plain = dec.update(cipher_bytes) + dec.finalize()
    
    # PKCS7 unpadding
    pad_len = plain[-1]
    if pad_len > 16 or pad_len == 0:
        raise ValueError(f"Invalid PKCS7 padding: {pad_len}")
    plain = plain[:-pad_len]
    
    # 解析结构: random(16B) + eventsLen(4B) + events
    # eventsLen 是4字节大端整数，表示events部分的长度
    if len(plain) < 20:
        raise ValueError(f"Decrypted data too short: {len(plain)} bytes")
    
    events_len = int.from_bytes(plain[16:20], 'big')
    
    # events 在最后 events_len 字节
    events_bytes = plain[-events_len:] if events_len > 0 else plain[20:]
    events_str = events_bytes.decode('utf-8')
    
    return json.loads(events_str)

# ── 签名验证 ──────────────────────────────────────
def verify_signature(sign_token: str, timestamp: str, nonce: str, data_encrypt: str, signature: str) -> bool:
    """
    蓝信回调签名验证
    signature = sha1(sort(sign_token, timestamp, nonce, data_encrypt))
    """
    params = sorted([sign_token, timestamp, nonce, data_encrypt])
    sign_str = "".join(params)
    computed = hashlib.sha1(sign_str.encode('utf-8')).hexdigest()
    return computed == signature

# ── HTTP 工具 ─────────────────────────────────────
def http_post(url: str, data: dict, headers: dict = None) -> dict:
    body = json.dumps(data).encode("utf-8")
    h = {"Content-Type": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=body, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.error(f"HTTP POST {url} failed: {e}")
        return {"errCode": -1, "errMsg": str(e)}

def http_get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "LanxinBot/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.error(f"HTTP GET {url} failed: {e}")
        return {"errCode": -1, "errMsg": str(e)}

# ── AppToken 管理 ─────────────────────────────────
def get_app_token() -> Optional[str]:
    now = time.time()
    if _token_cache["app_token"] and _token_cache["app_token_expire"] > now + 300:
        return _token_cache["app_token"]

    # 优先用 APP_SECRET 获取新 token
    if APP_SECRET:
        logger.info("🔄 使用 APP_SECRET 获取新 AppToken...")
        url = f"{API_GW}/v1/apptoken/create?grant_type=client_credential&appid={APP_ID}&secret={APP_SECRET}"
        result = http_get(url)
        if result.get("errCode") == 0:
            data = result.get("data", {})
            token = data.get("app_token") or data.get("appToken")
            expire = data.get("expires_in") or data.get("expiresIn", 7200)
            _token_cache["app_token"] = token
            _token_cache["app_token_expire"] = now + expire
            logger.info(f"✅ AppToken 获取成功，有效期 {expire}s")
            return token
        else:
            logger.error(f"❌ AppToken 获取失败: {result}")

    # 备用：直接使用 APP_TOKEN
    if APP_TOKEN_DIRECT:
        logger.info("⚠ 使用直接配置的 APP_TOKEN（可能已过期）")
        return APP_TOKEN_DIRECT

    return None

# ── AI 处理（Anthropic格式，支持多轮）──────────────
def hermes_chat(message: str, session_id: str) -> str:
    """通过 Hermes API Server (OpenAI 兼容) 处理消息"""
    try:
        url = f"{HERMES_API_URL}/v1/chat/completions"
        data = {
            "model": "hermes-agent",
            "messages": [{"role": "user", "content": message}],
        }
        body = json.dumps(data).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "X-Hermes-Session-Id": session_id,
        }
        # 添加 API Key 认证
        api_key = os.getenv("HERMES_API_KEY", "")
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            # OpenAI 格式: choices[0].message.content
            choices = result.get("choices", [])
            if choices:
                reply = choices[0].get("message", {}).get("content", "")
                if reply:
                    return reply
            logger.warning(f"⚠ Hermes API 返回空回复: {result}")
            return ""
    except Exception as e:
        logger.error(f"❌ Hermes API 调用失败: {e}")
        return ""


def ai_chat(message: str, session_id: str = "default") -> str:
    """调用AI模型（多Provider自动切换，支持多轮对话）"""
    import time as _time

    # Hermes 模式：优先使用 Hermes API
    if HERMES_MODE:
        logger.info(f"🤖 Hermes 模式: 调用 Hermes API (session: {session_id})")
        reply = hermes_chat(message, session_id)
        if reply:
            # 添加用户消息和回复到历史
            add_to_history(session_id, "user", message)
            add_to_history(session_id, "assistant", reply)
            return reply
        else:
            logger.warning("⚠ Hermes API 返回空，回退到直接调用 AI")
            # 回退到直接调用 AI（继续执行下面的逻辑）

    # 添加用户消息到历史
    add_to_history(session_id, "user", message)
    history = get_history(session_id)

    for provider in AI_PROVIDERS:
        if not provider["key"]:
            continue

        for attempt in range(2):
            try:
                if provider["format"] == "openai":
                    # OpenAI 兼容格式（带历史）
                    messages = [
                        {"role": "system", "content": "你是蓝信智能助手，友好、专业、简洁地回答用户问题。请用中文回复。"},
                    ] + history
                    data = {
                        "model": provider["model"],
                        "max_tokens": 2000,
                        "messages": messages,
                    }
                    body = json.dumps(data).encode("utf-8")
                    req = urllib.request.Request(provider["url"], data=body, headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {provider['key']}",
                    }, method="POST")
                    with urllib.request.urlopen(req, timeout=60) as resp:
                        result = json.loads(resp.read().decode("utf-8"))
                        reply = result["choices"][0]["message"]["content"]
                        add_to_history(session_id, "assistant", reply)
                        return reply

                elif provider["format"] == "anthropic":
                    # Anthropic 格式（带历史）
                    data = {
                        "model": provider["model"],
                        "max_tokens": 2000,
                        "system": "你是蓝信智能助手，友好、专业、简洁地回答用户问题。请用中文回复。",
                        "messages": history,
                    }
                    body = json.dumps(data).encode("utf-8")
                    req = urllib.request.Request(provider["url"], data=body, headers={
                        "Content-Type": "application/json",
                        "x-api-key": provider["key"],
                        "anthropic-version": "2023-06-01"
                    }, method="POST")
                    with urllib.request.urlopen(req, timeout=60) as resp:
                        result = json.loads(resp.read().decode("utf-8"))
                        reply = ""
                        for block in result.get("content", []):
                            if isinstance(block, dict) and block.get("type") == "text":
                                reply = block.get("text", "")
                                break
                        add_to_history(session_id, "assistant", reply)
                        return reply

            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 1:
                    logger.warning(f"⚠ {provider['name']} 429限流，尝试下一个provider")
                    break
                logger.error(f"{provider['name']} 调用失败: HTTP {e.code}")
                break
            except Exception as e:
                logger.error(f"{provider['name']} 调用失败: {e}")
                break

    # 失败时回滚历史中的用户消息
    if history and history[-1].get("role") == "user":
        history.pop()
    return "🤖 抱歉，AI服务暂时不可用，请稍后再试。"

# ── 发送消息 ──────────────────────────────────────
def send_private_message(user_id: str, content: str, msg_type: str = "text"):
    """发送私聊消息（蓝信智能机器人API）"""
    app_token = get_app_token()
    if not app_token:
        logger.error("❌ 无法获取AppToken")
        return False

    # 构造消息体
    if msg_type == "text":
        msg_data = {"text": {"content": content}}
    elif msg_type == "markdown":
        msg_data = {"markdown": {"content": content}}
    else:
        msg_data = {"text": {"content": content}}

    # 蓝信API: POST /v1/bot/messages/create?app_token=XXX
    url = f"{API_GW}/v1/bot/messages/create?app_token={app_token}"
    data = {
        "userIdList": [user_id],
        "msgType": msg_type,
        "msgData": msg_data,
    }

    result = http_post(url, data)
    if result.get("errCode") == 0:
        logger.info(f"✅ 消息发送成功: {user_id}")
        return True
    else:
        logger.error(f"❌ 消息发送失败: {result}")
        return False

def send_group_message(group_id: str, content: str, msg_type: str = "text"):
    """发送群聊消息"""
    app_token = get_app_token()
    if not app_token:
        logger.error("❌ 无法获取AppToken")
        return False

    if msg_type == "text":
        msg_data = {"text": {"content": content}}
    elif msg_type == "markdown":
        msg_data = {"markdown": {"content": content}}
    else:
        msg_data = {"text": {"content": content}}

    # 蓝信API: POST /v1/messages/group/create?app_token=XXX
    url = f"{API_GW}/v1/messages/group/create?app_token={app_token}"
    data = {
        "groupId": group_id,
        "msgType": msg_type,
        "msgData": msg_data,
    }

    result = http_post(url, data)
    if result.get("errCode") == 0:
        logger.info(f"✅ 群聊消息发送成功: {group_id}")
        return True
    else:
        logger.error(f"❌ 群聊消息发送失败: {result}")
        return False

# ── 消息处理（异步） ──────────────────────────────
def handle_private_message_async(open_id: str, text: str, msg_id: str = ""):
    """异步处理私聊消息并回复"""
    try:
        # 消息去重
        if msg_id and msg_id in _processed_msgs:
            logger.info(f"⏭ 跳过重复消息: {msg_id}")
            return
        if msg_id:
            _processed_msgs.add(msg_id)
            if len(_processed_msgs) > 1000:
                _processed_msgs.clear()

        # 消息已收到（蓝信不支持reactions API）
        # 私聊session_id
        session_id = f"private:{open_id}"

        # 检查特殊命令
        if text.strip().lower() in ("/clear", "清除记忆", "重置对话"):
            clear_history(session_id)
            reply = "🧹 对话记忆已清除，可以开始新话题了。"
            logger.info(f"🧹 清除对话历史: {session_id}")
            send_message_auto("private", open_id, reply)
            return
        if text.strip().lower() in ("/help", "帮助", "功能"):
            reply = (
                "🤖 蓝信智能助手功能：\n\n"
                "💬 多轮对话 — 支持上下文记忆（最多20轮）\n"
                "📝 私聊/群聊 — 均支持智能回复\n"
                "🧹 /clear — 清除对话记忆\n"
                "❓ /help — 显示此帮助\n\n"
                "直接发消息即可开始对话！"
            )
            send_message_auto("private", open_id, reply)
            return

        logger.info(f"💬 处理私聊消息: {open_id} -> {text}")

        # AI处理（带session_id保持上下文）
        if HERMES_MODE:
            reply = hermes_chat(text, session_id)
            if not reply:
                logger.warning("⚠ Hermes 模式无回复，降级到 MiMo")
                reply = ai_chat(text, session_id)
        else:
            reply = ai_chat(text, session_id)
        logger.info(f"🤖 AI回复: {reply[:100]}...")
        
        # 发送回复
        send_message_auto("private", open_id, reply)
    except Exception as e:
        logger.error(f"❌ 消息处理失败: {e}")

def handle_group_message_async(group_id: str, sender_id: str, text: str, msg_id: str = ""):
    """异步处理群聊消息并回复"""
    try:
        # 消息去重
        if msg_id and msg_id in _processed_msgs:
            logger.info(f"⏭ 跳过重复群聊消息: {msg_id}")
            return
        if msg_id:
            _processed_msgs.add(msg_id)
            if len(_processed_msgs) > 1000:
                _processed_msgs.clear()

        # 消息已收到（蓝信不支持reactions API）
        # 检查群聊特殊命令
        group_session = f"group:{group_id}:{sender_id}"
        if text.strip().lower() in ("/clear", "清除记忆", "重置对话"):
            clear_history(group_session)
            send_group_message(group_id, "🧹 对话记忆已清除。")
            return
        if text.strip().lower() in ("/help", "帮助", "功能"):
            send_group_message(group_id, "🤖 蓝信助手：支持多轮对话、上下文记忆。发 /clear 清除记忆。")
            return
        logger.info(f"👥 处理群聊消息: group={group_id}, sender={sender_id} -> {text}")
        # AI处理（带群聊session_id）
        if HERMES_MODE:
            reply = hermes_chat(text, group_session)
            if not reply:
                logger.warning("⚠ Hermes 模式无回复，降级到 MiMo")
                reply = ai_chat(text, group_session)
        else:
            reply = ai_chat(text, group_session)
        logger.info(f"🤖 群聊AI回复: {reply[:100]}...")
        # 发送回复到群聊
        send_message_auto("group", group_id, reply)
    except Exception as e:
        logger.error(f"❌ 群聊消息处理失败: {e}")

# ── API 路由 ──────────────────────────────────────

@app.get("/")
async def root():
    return {"status": "ok", "service": "蓝信智能机器人", "version": "2.0.0"}

@app.get("/health")
async def health():
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}

@app.get("/callback")
async def callback_verify(request: Request):
    """蓝信回调地址验证（GET请求）"""
    challenge = request.query_params.get("challenge", "")
    timestamp = request.query_params.get("timestamp", "")
    nonce = request.query_params.get("nonce", "")
    signature = request.query_params.get("signature", "")
    
    logger.info(f"🔗 回调验证请求: challenge={challenge}")
    
    # 返回challenge值
    return {"challenge": challenge}

@app.post("/callback")
async def callback(request: Request):
    """接收蓝信回调消息（加密数据）"""
    try:
        # 获取URL参数
        timestamp = request.query_params.get("timestamp", "")
        nonce = request.query_params.get("nonce", "")
        signature = request.query_params.get("signature", "")

        # 读取请求体
        body = await request.body()
        body_json = json.loads(body.decode("utf-8"))
        data_encrypt = body_json.get("data_encrypt", "")
        if not data_encrypt:
            logger.warning("⚠ 回调数据中没有 data_encrypt 字段")
            return {"errCode": 0, "errMsg": "OK"}
        logger.info(f"📩 收到加密回调 (长度: {len(data_encrypt)})"); logger.debug(f"📩 完整回调数据: {data_encrypt}")
        # 签名验证
        if signature:
            valid = verify_signature(SIGN_TOKEN, timestamp, nonce, data_encrypt, signature)
            if valid:
                logger.info("✅ 签名验证通过")
            else:
                logger.warning("⚠ 签名验证失败（继续处理）")
        # AES解密
        try:
            events = decrypt_message(data_encrypt)
            logger.info(f"🔓 解密成功: {json.dumps(events, ensure_ascii=False)[:500]}")
        except Exception as e:
            logger.error(f"❌ 解密失败: {e}")
            return {"errCode": 0, "errMsg": "OK"}
        # 处理事件（蓝信回调格式: events数组）
        events_list = events.get("events", [])
        if not events_list:
            logger.info(f"📨 空事件列表")
            return {"errCode": 0, "errMsg": "OK"}
        for event in events_list:
            event_type = event.get("type", "") or event.get("eventType", "")
            event_data = event.get("data", {})
            event_id = event.get("id", "")
            
            logger.info(f"📨 事件: type={event_type}, id={event_id}")
            
            if event_type == "bot_private_message":
                # 私聊消息
                open_id = event_data.get("FromStaffId", "") or event_data.get("from", "")
                msg_type = event_data.get("msgType", "text")
                msg_data = event_data.get("msgData", {})
                
                # 提取文本内容
                if msg_type == "text":
                    text_obj = msg_data.get("text", {})
                    text = text_obj.get("Content", "") or text_obj.get("content", "")
                else:
                    text = str(msg_data)
                
                if not text:
                    logger.warning(f"⚠ 消息内容为空: {event_data}")
                    continue
                
                # 异步处理
                thread = threading.Thread(target=handle_private_message_async, args=(open_id, text, event_id))
                thread.daemon = True
                thread.start()
                
            elif event_type == "bot_group_message":
                # 群聊消息
                logger.info(f"👥 群聊消息: {json.dumps(event_data, ensure_ascii=False)[:200]}")
                
                # 提取群聊ID和发送者ID
                group_id = event_data.get("ChatId", "") or event_data.get("chatId", "") or event_data.get("groupId", "")
                sender_id = event_data.get("FromStaffId", "") or event_data.get("from", "") or event_data.get("senderId", "")
                msg_type = event_data.get("msgType", "text")
                msg_data = event_data.get("msgData", {})
                
                # 提取文本内容
                if msg_type == "text":
                    text_obj = msg_data.get("text", {})
                    text = text_obj.get("Content", "") or text_obj.get("content", "")
                else:
                    text = str(msg_data)
                
                if not text:
                    logger.warning(f"⚠ 群聊消息内容为空: {event_data}")
                    continue
                
                # 检查是否需要@机器人 (可选: 只响应@消息)
                # 蓝信群聊中，机器人默认接收所有消息
                # 如需只响应@消息，可在此添加判断
                
                # 异步处理群聊消息
                thread = threading.Thread(target=handle_group_message_async, args=(group_id, sender_id, text, event_id))
                thread.daemon = True
                thread.start()
                
            elif event_type == "app_install_org":
                logger.info(f"📱 应用被安装")
                
            else:
                logger.info(f"📨 未处理事件: {event_type}")

        return {"errCode": 0, "errMsg": "OK"}

    except Exception as e:
        logger.error(f"❌ 回调处理失败: {e}", exc_info=True)
        return {"errCode": 0, "errMsg": "OK"}

@app.get("/api/v1/status")
async def status():
    return {
        "app_id": APP_ID,
        "api_gw": API_GW,
        "app_token_cached": bool(_token_cache["app_token"]),
        "app_token_expire_in": max(0, int(_token_cache["app_token_expire"] - time.time())),
        "processed_msgs": len(_processed_msgs),
        "aes_key_configured": bool(AES_KEY_B64),
        "active_conversations": len(_chat_histories),
        "total_history_messages": sum(len(h) for h in _chat_histories.values()),
        "hermes_mode": HERMES_MODE,
        "hermes_api_url": HERMES_API_URL,
    }

@app.get("/api/v1/history/{session_id}")
async def get_session_history(session_id: str):
    """查看指定会话的历史"""
    history = get_history(session_id)
    return {"session_id": session_id, "messages": history, "count": len(history)}

@app.post("/api/v1/history/{session_id}/clear")
async def clear_session_history(session_id: str):
    """清除指定会话历史"""
    clear_history(session_id)
    return {"status": "cleared", "session_id": session_id}

@app.post("/api/v1/hermes/reply")
async def hermes_reply(request: Request):
    """Hermes 回调接口：接收 Hermes 的回复并发送给蓝信用户"""
    try:
        data = await request.json()
        chat_id = data.get("chat_id", "")
        message = data.get("message", "")
        source = data.get("source", "hermes")

        if not chat_id or not message:
            raise HTTPException(400, "缺少 chat_id 或 message")

        logger.info(f"📨 Hermes 回调: chat_id={chat_id}, message={message[:50]}...")

        # 判断是私聊还是群聊
        if chat_id.startswith("private:"):
            user_id = chat_id.split(":")[1]
            send_private_message(user_id, message)
        elif chat_id.startswith("group:"):
            parts = chat_id.split(":")
            if len(parts) >= 2:
                group_id = parts[1]
                send_group_message(group_id, message)
        else:
            # 默认作为私聊处理
            send_private_message(chat_id, message)

        return {"errCode": 0, "msg": "发送成功"}

    except Exception as e:
        logger.error(f"❌ Hermes 回调失败: {e}")
        raise HTTPException(500, str(e))


@app.post("/api/v1/test/send")
async def test_send(request: Request):
    """测试发送消息"""
    data = await request.json()
    open_id = data.get("open_id")
    content = data.get("content", "测试消息")
    if not open_id:
        raise HTTPException(400, "缺少open_id")
    send_private_message(open_id, content)
    return {"errCode": 0, "msg": "发送成功"}

# ── 启动 ──────────────────────────────────────────


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8805)
    parser.add_argument("--host", default="0.0.0.0")
    args = parser.parse_args()

    hermes_status = "✅ 已启用" if HERMES_MODE else "❌ 未启用"
    print(f"""
╔══════════════════════════════════════════════════╗
║       🤖 蓝信智能机器人服务 v2.0.0             ║
╠══════════════════════════════════════════════════╣
║  服务地址: http://{args.host}:{args.port}             ║
║  回调地址: http://47.93.43.247/lanxin/callback  ║
║  AppId:    {APP_ID}                   ║
║  AES解密:  ✅ 已配置                              ║
║  Hermes:   {hermes_status}                       ║
║  功能: 接收消息 → AES解密 → AI处理 → 自动回复  ║
╚══════════════════════════════════════════════════╝
""")

    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
