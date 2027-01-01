"""Minimal, zero-dependency RFC 8032 Ed25519 signing and verification.

Used by the release signing script (``scripts/sign_release.py``) and the
auto-updater (``abso/core/updater.py``) to authenticate ``SHA256SUMS.txt``
before any update installer is downloaded or staged.
"""

from __future__ import annotations

import hashlib
import secrets

# Curve25519 field prime and Ed25519 subgroup order (RFC 8032 Section 5.1).
P = (1 << 255) - 19
L = (1 << 252) + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, P - 2, P)) % P
_2D = (2 * _D) % P
_SQRT_M1 = pow(2, (P - 1) // 4, P)

_Point = tuple[int, int, int, int]
_IDENTITY: _Point = (0, 1, 1, 0)


def _recover_x(y: int, x_sign: int) -> int | None:
    """Recover canonical x coordinate from y and sign bit (RFC 8032 5.1.3)."""
    y2 = (y * y) % P
    u = (y2 - 1) % P
    v = (_D * y2 + 1) % P
    v3 = (v * v * v) % P
    v7 = (v3 * v3 * v) % P
    x = (u * v3 * pow((u * v7) % P, (P - 5) // 8, P)) % P
    vx2 = (v * x * x) % P
    if vx2 != u:
        if vx2 == (-u) % P:
            x = (x * _SQRT_M1) % P
        else:
            return None
    if x == 0 and x_sign == 1:
        return None
    if (x & 1) != x_sign:
        x = (P - x) % P
    return x


_BY = (4 * pow(5, P - 2, P)) % P
_BX = _recover_x(_BY, 0)
assert _BX is not None
BASE_POINT: _Point = (_BX, _BY, 1, (_BX * _BY) % P)


def _point_add(p1: _Point, p2: _Point) -> _Point:
    """Unified twisted Edwards extended-coordinate addition (RFC 8032 5.1.4)."""
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % P
    b = ((y1 + x1) * (y2 + x2)) % P
    c = (t1 * _2D * t2) % P
    d = (2 * z1 * z2) % P
    e = (b - a) % P
    f = (d - c) % P
    g = (d + c) % P
    h = (b + a) % P
    return ((e * f) % P, (g * h) % P, (f * g) % P, (e * h) % P)


def _scalar_mult(scalar: int, point: _Point) -> _Point:
    """Multiply a curve point by a non-negative integer scalar."""
    result = _IDENTITY
    addend = point
    k = scalar
    while k > 0:
        if k & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        k >>= 1
    return result


def _encode_point(point: _Point) -> bytes:
    """Encode an extended point into 32 little-endian bytes (RFC 8032 5.1.2)."""
    x, y, z, _ = point
    z_inv = pow(z, P - 2, P)
    ax = (x * z_inv) % P
    ay = (y * z_inv) % P
    encoded = bytearray(ay.to_bytes(32, "little"))
    encoded[31] |= (ax & 1) << 7
    return bytes(encoded)


def _decode_point(data: bytes) -> _Point | None:
    """Decode 32 bytes into an extended point, rejecting non-canonical encodings."""
    if len(data) != 32:
        return None
    y = int.from_bytes(data, "little") & ((1 << 255) - 1)
    if y >= P:
        return None
    x_sign = data[31] >> 7
    x = _recover_x(y, x_sign)
    if x is None:
        return None
    return (x, y, 1, (x * y) % P)


def _point_equal(p1: _Point, p2: _Point) -> bool:
    """Compare two extended points without modular inversion."""
    x1, y1, z1, _ = p1
    x2, y2, z2, _ = p2
    return ((x1 * z2 - x2 * z1) % P == 0) and ((y1 * z2 - y2 * z1) % P == 0)


def _expand_seed(seed: bytes) -> tuple[int, bytes]:
    if not isinstance(seed, (bytes, bytearray)) or len(seed) != 32:
        raise ValueError("Ed25519 private seed must be exactly 32 bytes")
    digest = bytearray(hashlib.sha512(seed).digest())
    digest[0] &= 248
    digest[31] &= 127
    digest[31] |= 64
    scalar = int.from_bytes(digest[:32], "little")
    return scalar, bytes(digest[32:])


def generate_seed() -> bytes:
    """Generate a cryptographically random 32-byte Ed25519 private seed."""
    return secrets.token_bytes(32)


def public_key_from_seed(seed: bytes) -> bytes:
    """Derive the 32-byte Ed25519 public key from a 32-byte private seed."""
    scalar, _ = _expand_seed(seed)
    return _encode_point(_scalar_mult(scalar, BASE_POINT))


def generate_keypair() -> tuple[bytes, bytes]:
    """Return a fresh ``(private_seed_32_bytes, public_key_32_bytes)`` tuple."""
    seed = generate_seed()
    return seed, public_key_from_seed(seed)


def sign(seed: bytes, message: bytes) -> bytes:
    """Produce a deterministic 64-byte RFC 8032 Ed25519 signature over *message*."""
    scalar, prefix = _expand_seed(seed)
    public_key = _encode_point(_scalar_mult(scalar, BASE_POINT))
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % L
    r_bytes = _encode_point(_scalar_mult(r, BASE_POINT))
    k = int.from_bytes(hashlib.sha512(r_bytes + public_key + message).digest(), "little") % L
    s = (r + k * scalar) % L
    return r_bytes + s.to_bytes(32, "little")


def verify(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Return True iff *signature* is a valid canonical Ed25519 signature for *message*."""
    if (
        not isinstance(public_key, (bytes, bytearray))
        or not isinstance(message, (bytes, bytearray))
        or not isinstance(signature, (bytes, bytearray))
    ):
        return False
    pub_bytes = bytes(public_key)
    msg_bytes = bytes(message)
    sig_bytes = bytes(signature)
    if len(pub_bytes) != 32 or len(sig_bytes) != 64:
        return False

    a_point = _decode_point(pub_bytes)
    r_bytes = sig_bytes[:32]
    r_point = _decode_point(r_bytes)
    s = int.from_bytes(sig_bytes[32:], "little")
    if a_point is None or r_point is None or s >= L:
        return False

    k = int.from_bytes(hashlib.sha512(r_bytes + pub_bytes + msg_bytes).digest(), "little") % L
    lhs = _scalar_mult(s, BASE_POINT)
    rhs = _point_add(r_point, _scalar_mult(k, a_point))
    return _point_equal(lhs, rhs)
