"""密码哈希、会话令牌与 CSRF 令牌。

安全约定（设计文档 6.1/6.2、8.2）：
- 密码只存 argon2id 哈希，不存明文、不回显、不写日志；
- 会话令牌 32 字节随机，服务端只存 SHA-256 摘要；
- CSRF 令牌用会话密钥 HMAC 签名，并绑定当前会话（匿名时绑定匿名凭证），
  前端从 GET /auth/csrf 取回后放进 X-CSRF-Token 头。
"""
import base64
import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()
UNKNOWN_ACCOUNT_HASH = _hasher.hash(secrets.token_urlsafe(32))

CSRF_HEADER = "X-CSRF-Token"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def issue_csrf_token(secret: str, binding: str) -> str:
    """生成绑定到 binding（会话摘要或匿名凭证）的签名令牌。"""
    nonce = secrets.token_urlsafe(16)
    message = f"{binding}.{nonce}".encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    return f"{_b64(nonce.encode('utf-8'))}.{_b64(signature)}"


def verify_csrf_token(secret: str, binding: str, token: str) -> bool:
    try:
        nonce_part, signature_part = token.split(".", 1)
        nonce = base64.urlsafe_b64decode(nonce_part + "=" * (-len(nonce_part) % 4)).decode("utf-8")
        expected = hmac.new(
            secret.encode("utf-8"), f"{binding}.{nonce}".encode("utf-8"), hashlib.sha256
        ).digest()
        given = base64.urlsafe_b64decode(signature_part + "=" * (-len(signature_part) % 4))
        return hmac.compare_digest(expected, given)
    except (ValueError, TypeError):
        return False
