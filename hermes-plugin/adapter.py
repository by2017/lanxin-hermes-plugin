"""
蓝信 (Lanxin) Hermes 平台适配器

实现 BasePlatformAdapter 接口，处理蓝信回调消息。
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import time
from typing import Optional

from aiohttp import web

logger = logging.getLogger(__name__)

from gateway.platforms.base import (
    BasePlatformAdapter,
    SendResult,
    MessageEvent,
    MessageType,
)
from gateway.config import Platform


# ── 蓝信 API 客户端 ──────────────────────────────────────────

class LanxinClient:
    """蓝信开放平台 API 封装"""

    def __init__(self, app_id: str, app_secret: str, api_gw: str):
        self.app_id = app_id
        self.app_secret = app_secret
        self.api_gw = api_gw.rstrip("/")
        self._token: Optional[str] = None
        self._token_expires: float = 0

    async def _request(self, method: str, path: str, data: dict = None) -> dict:
        """发送 HTTP 请求"""
        import aiohttp
        url = f"{self.api_gw}{path}"
        headers = {"Content-Type": "application/json"}

        async with aiohttp.ClientSession() as session:
            if method == "GET":
                async with session.get(url, headers=headers, params=data, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    return await resp.json()
            else:
                async with session.post(url, headers=headers, json=data, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    return await resp.json()

    async def get_token(self) -> str:
        """获取 App Token（带缓存）"""
        if self._token and time.time() < self._token_expires:
            return self._token

        result = await self._request("POST", "/v1/token", {
            "appId": self.app_id,
            "secret": self.app_secret,
        })

        if result.get("errCode") == 0:
            self._token = result["data"]["token"]
            self._token_expires = time.time() + 7000  # 提前刷新
            return self._token
        raise Exception(f"获取 Token 失败: {result}")

    async def send_message(self, chat_type: str, chat_id: str, content: str) -> dict:
        """发送消息"""
        token = await self.get_token()
        endpoint = "private" if chat_type == "private" else "group"
        return await self._request("POST", f"/v1/message/{endpoint}/send", {
            "receiveId": chat_id,
            "contentType": "text",
            "content": content,
            "type": "text",
        })


# ── AES 解密 ──────────────────────────────────────────────────

def decrypt_aes(ciphertext_b64: str, key_b64: str) -> dict:
    """解密蓝信回调消息 (AES-256-CBC)"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.backends import default_backend

    key_bytes = base64.b64decode(key_b64 + "==")
    iv = key_bytes[:16]
    ciphertext = base64.b64decode(ciphertext_b64)

    cipher = Cipher(algorithms.AES(key_bytes), modes.CBC(iv), backend=default_backend())
    decryptor = cipher.decryptor()
    plaintext = decryptor.update(ciphertext) + decryptor.finalize()

    # PKCS7 padding
    pad_len = plaintext[-1]
    plaintext = plaintext[:-pad_len]

    return json.loads(plaintext.decode("utf-8"))


def verify_signature(token: str, timestamp: str, nonce: str,
                     data_encrypt: str, signature: str) -> bool:
    """验证回调签名 (HMAC-SHA256)"""
    sign_str = f"{timestamp}\n{nonce}\n{data_encrypt}\n"
    expected = hmac.new(
        token.encode("utf-8"),
        sign_str.encode("utf-8"),
        hashlib.sha256
    ).digest()
    return hmac.compare_digest(base64.b64encode(expected).decode(), signature)


# ── Hermes 平台适配器 ──────────────────────────────────────────

class LanxinAdapter(BasePlatformAdapter):
    """蓝信平台适配器"""

    def __init__(self, config, **kwargs):
        platform = Platform("lanxin")
        super().__init__(config=config, platform=platform)

        extra = getattr(config, "extra", {}) or {}
        self.app_id = os.getenv("LANXIN_APP_ID") or extra.get("app_id", "")
        self.app_secret = os.getenv("LANXIN_APP_SECRET") or extra.get("app_secret", "")
        self.api_gw = os.getenv("LANXIN_API_GW") or extra.get("api_gw", "")
        self.aes_key = os.getenv("LANXIN_AES_KEY") or extra.get("aes_key", "")
        self.sign_token = os.getenv("LANXIN_SIGN_TOKEN") or extra.get("sign_token", "")
        self.bot_port = int(os.getenv("LANXIN_BOT_PORT") or extra.get("bot_port", 8805))

        # 用户白名单
        allowed_users = os.getenv("LANXIN_ALLOWED_USERS") or extra.get("allowed_users", "")
        self.allowed_users = set(u.strip() for u in allowed_users.split(",") if u.strip())
        self.allow_all = (os.getenv("LANXIN_ALLOW_ALL_USERS", "").lower() in {"true", "1", "yes"}
                          or not self.allowed_users)

        self.client = LanxinClient(self.app_id, self.app_secret, self.api_gw)
        self._app: Optional[web.Application] = None
        self._runner: Optional[web.AppRunner] = None
        self._site: Optional[web.TCPSite] = None

    @property
    def name(self) -> str:
        return "蓝信"

    async def connect(self) -> bool:
        """启动 HTTP 回调服务"""
        try:
            self._app = web.Application()
            self._app.router.add_get("/callback", self._handle_verify)
            self._app.router.add_post("/callback", self._handle_callback)
            self._app.router.add_get("/health", self._handle_health)

            self._runner = web.AppRunner(self._app)
            await self._runner.setup()
            self._site = web.TCPSite(self._runner, "0.0.0.0", self.bot_port)
            await self._site.start()

            logger.info("蓝信回调服务已启动，端口: %d", self.bot_port)
            return True

        except Exception as e:
            logger.error("蓝信服务启动失败: %s", e)
            self._set_fatal_error("start_failed", str(e), retryable=True)
            return False

    async def disconnect(self):
        """停止服务"""
        if self._site:
            await self._site.stop()
        if self._runner:
            await self._runner.cleanup()
        logger.info("蓝信服务已停止")

    def _is_user_allowed(self, user_id: str) -> bool:
        """检查用户是否在白名单"""
        return self.allow_all or user_id in self.allowed_users

    async def _handle_verify(self, request: web.Request) -> web.Response:
        """处理蓝信回调验证 (GET)"""
        challenge = request.query.get("challenge", "")
        return web.Response(text=challenge)

    async def _handle_callback(self, request: web.Request) -> web.Response:
        """处理蓝信回调消息 (POST)"""
        try:
            body = await request.json()
            data_encrypt = body.get("data", "")
            signature = body.get("signature", "")
            timestamp = body.get("timestamp", "")
            nonce = body.get("nonce", "")

            # 签名验证
            if self.sign_token:
                if not verify_signature(self.sign_token, timestamp, nonce, data_encrypt, signature):
                    logger.warning("签名验证失败")
                    return web.json_response({"errCode": 401, "msg": "签名错误"})

            # AES 解密
            if self.aes_key:
                data = decrypt_aes(data_encrypt, self.aes_key)
            else:
                data = json.loads(data_encrypt)

            # 只处理消息类型
            if data.get("type") != "message":
                return web.json_response({"errCode": 0, "msg": "ok"})

            # 提取消息
            content = data.get("content", "")
            chat_type = data.get("chatType", "private")
            sender_id = data.get("senderId", "")
            chat_id = data.get("chatId", "")
            message_id = data.get("messageId", "")

            # 解析文本
            if isinstance(content, str):
                try:
                    content_obj = json.loads(content)
                    text = content_obj.get("text", content)
                except json.JSONDecodeError:
                    text = content
            else:
                text = str(content)

            if not text.strip():
                return web.json_response({"errCode": 0, "msg": "ok"})

            # 用户权限检查
            if not self._is_user_allowed(sender_id):
                logger.info("用户 %s 不在白名单", sender_id)
                return web.json_response({"errCode": 0, "msg": "ok"})

            # 构造 session_id
            if chat_type == "private":
                session_id = f"private:{sender_id}"
            else:
                session_id = f"group:{chat_id}:{sender_id}"

            # 异步处理消息
            asyncio.create_task(self._process_message(
                session_id=session_id,
                user_id=sender_id,
                chat_id=chat_id,
                chat_type=chat_type,
                text=text,
                message_id=message_id,
            ))

            return web.json_response({"errCode": 0, "msg": "ok"})

        except Exception as e:
            logger.error("处理回调异常: %s", e, exc_info=True)
            return web.json_response({"errCode": 500, "msg": str(e)})

    async def _process_message(self, session_id: str, user_id: str,
                               chat_id: str, chat_type: str,
                               text: str, message_id: str):
        """通过 Hermes Agent 处理消息"""
        try:
            event = MessageEvent(
                platform="lanxin",
                chat_id=session_id,
                user_id=user_id,
                text=text,
                message_type=MessageType.TEXT,
                timestamp=time.time(),
                raw={"message_id": message_id, "chat_type": chat_type, "chat_id": chat_id},
            )

            result = await self._gateway.process_message(event)

            if result and result.text:
                if chat_type == "private":
                    await self.client.send_message("private", user_id, result.text)
                else:
                    await self.client.send_message("group", chat_id, result.text)

        except Exception as e:
            logger.error("处理消息异常: %s", e, exc_info=True)

    async def _handle_health(self, request: web.Request) -> web.Response:
        """健康检查"""
        return web.json_response({"status": "ok", "platform": "lanxin"})

    async def send(
        self,
        chat_id: str,
        content: str,
        reply_to: Optional[str] = None,
        **kwargs
    ) -> SendResult:
        """发送消息（供 Hermes 调用）"""
        try:
            if chat_id.startswith("private:"):
                user_id = chat_id.split(":")[1]
                await self.client.send_message("private", user_id, content)
            elif chat_id.startswith("group:"):
                group_id = chat_id.split(":")[1]
                await self.client.send_message("group", group_id, content)
            else:
                return SendResult(success=False, error=f"未知 chat_id 格式: {chat_id}")

            return SendResult(success=True)

        except Exception as e:
            logger.error("发送消息失败: %s", e)
            return SendResult(success=False, error=str(e))

    async def send_typing(self, chat_id: str) -> None:
        """发送打字指示器（蓝信不支持，忽略）"""
        pass

    async def send_image(
        self,
        chat_id: str,
        image_url: str,
        caption: Optional[str] = None,
        **kwargs
    ) -> SendResult:
        """发送图片（蓝信仅支持文本，发送提示）"""
        text = f"[图片] {caption}" if caption else "[图片]"
        return await self.send(chat_id, text, **kwargs)


# ── 插件注册 ──────────────────────────────────────────────────

def check_requirements() -> bool:
    """检查必需的环境变量"""
    return bool(
        os.getenv("LANXIN_APP_ID") and
        os.getenv("LANXIN_APP_SECRET") and
        os.getenv("LANXIN_API_GW")
    )


def validate_config(config) -> bool:
    """验证配置"""
    extra = getattr(config, "extra", {}) or {}
    return bool(
        (os.getenv("LANXIN_APP_ID") or extra.get("app_id")) and
        (os.getenv("LANXIN_APP_SECRET") or extra.get("app_secret")) and
        (os.getenv("LANXIN_API_GW") or extra.get("api_gw"))
    )


def is_connected(config) -> bool:
    """检查是否已连接"""
    return check_requirements()


def _env_enablement() -> dict | None:
    """从环境变量加载配置"""
    app_id = os.getenv("LANXIN_APP_ID", "").strip()
    app_secret = os.getenv("LANXIN_APP_SECRET", "").strip()
    api_gw = os.getenv("LANXIN_API_GW", "").strip()

    if not app_id or not app_secret or not api_gw:
        return None

    return {
        "app_id": app_id,
        "app_secret": app_secret,
        "api_gw": api_gw,
        "aes_key": os.getenv("LANXIN_AES_KEY", ""),
        "sign_token": os.getenv("LANXIN_SIGN_TOKEN", ""),
        "allowed_users": os.getenv("LANXIN_ALLOWED_USERS", ""),
    }


def register(ctx):
    """插件入口"""
    ctx.register_platform(
        name="lanxin",
        label="蓝信",
        adapter_factory=lambda cfg: LanxinAdapter(cfg),
        check_fn=check_requirements,
        validate_config=validate_config,
        is_connected=is_connected,
        required_env=["LANXIN_APP_ID", "LANXIN_APP_SECRET", "LANXIN_API_GW"],
        install_hint="pip install cryptography aiohttp",
        env_enablement_fn=_env_enablement,
        allowed_users_env="LANXIN_ALLOWED_USERS",
        allow_all_env="LANXIN_ALLOW_ALL_USERS",
        emoji="🔵",
        platform_hint="You are chatting via 蓝信 (Lanxin). Use plain text only. Max 500 chars.",
        max_message_length=500,
    )
