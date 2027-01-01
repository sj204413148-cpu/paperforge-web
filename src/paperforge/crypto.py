"""Security primitives: scrypt password hashing, Fernet secret encryption, tokens, and SSRF guard."""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import secrets
import socket
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

from .config import get_encryption_secret


# ------------------------------------------------------------------ Password Hashing (scrypt)
def hash_password(password: str) -> str:
    if not password or len(password) < 8:
        raise ValueError("密码长度至少为 8 位")
    salt = secrets.token_bytes(16)
    n, r, p = 2**14, 8, 1
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return (
        f"scrypt${n}${r}${p}$"
        f"{base64.b64encode(salt).decode('ascii')}$"
        f"{base64.b64encode(dk).decode('ascii')}"
    )


def verify_password(password: str, encoded: str) -> bool:
    if not password or not encoded:
        return False
    try:
        alg, n_s, r_s, p_s, salt_b64, dk_b64 = encoded.split("$")
        if alg != "scrypt":
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(dk_b64.encode("ascii"))
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


# ------------------------------------------------------------------ Fernet Secret Encryption
def _fernet() -> Fernet:
    raw = get_encryption_secret().encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(raw).digest())
    return Fernet(key)


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise ValueError("密钥解密失败，请检查 KEY_ENCRYPTION_SECRET 是否发生变更或重新填写 API Key") from exc


# ------------------------------------------------------------------ Tokens & Digests
def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_token(prefix: str = "", nbytes: int = 32) -> str:
    raw = secrets.token_urlsafe(nbytes)
    return f"{prefix}{raw}" if prefix else raw


# ------------------------------------------------------------------ SSRF Protection
def resolve_host_ips(hostname: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0]:
            ips.append(str(sockaddr[0]))
    return list(dict.fromkeys(ips))


def _is_forbidden_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    # Unwrap IPv4-mapped IPv6 addresses like ::ffff:127.0.0.1
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def resolve_and_validate_public_ip(hostname: str, port: int) -> str:
    """Resolve hostname right before TCP connect and return a pinned public IP.

    Blocks localhost/internal suffixes and rejects if *any* resolved IP is private,
    loopback, link-local, multicast, reserved, or unspecified (mitigates DNS rebinding).
    """
    host = (hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("Base URL 缺少有效主机名")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("不允许指向本地或内网地址")

    try:
        ipaddress.ip_address(host)
        if _is_forbidden_ip(host):
            raise ValueError("不允许指向私有、回环或保留 IP 地址")
        return host
    except ValueError as exc:
        if "不允许" in str(exc):
            raise

    try:
        ips = resolve_host_ips(host, port)
    except socket.gaierror as exc:
        raise ValueError(f"无法解析目标主机域名：{host}") from exc

    if not ips:
        raise ValueError(f"目标主机域名无有效解析记录：{host}")
    for ip_str in ips:
        if _is_forbidden_ip(ip_str):
            raise ValueError("目标域名解析到了受限内网/保留地址（已拦截）")
    return ips[0]


def validate_external_base_url(url: str, *, allow_private: bool = False) -> str:
    """Validate an OpenAI-compatible base URL against SSRF in public web mode."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        raise ValueError("请填写 API Base URL")
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if allow_private:
        if scheme not in ("http", "https"):
            raise ValueError("Base URL 必须以 http:// 或 https:// 开头")
    else:
        if scheme != "https":
            raise ValueError("公网模式下自定义 Base URL 必须使用 https://")

    if parsed.username or parsed.password:
        raise ValueError("Base URL 不允许包含用户名或密码")

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Base URL 缺少有效主机名")

    if allow_private:
        return cleaned

    port = parsed.port or 443
    resolve_and_validate_public_ip(host, port)
    return cleaned
