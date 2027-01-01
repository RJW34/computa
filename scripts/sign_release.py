#!/usr/bin/env python
"""Generate an Ed25519 release signing keypair and sign/verify SHA256SUMS.txt.

Usage:
    # 1. Generate a private signing key OUTSIDE any git repo (one-time):
    python scripts/sign_release.py keygen --out %USERPROFILE%\\.computa-signing\\release-ed25519.key

    # 2. Sign dist/SHA256SUMS.txt before publishing a GitHub release:
    python scripts/sign_release.py sign --key %USERPROFILE%\\.computa-signing\\release-ed25519.key --in dist/SHA256SUMS.txt

    # 3. Verify dist/SHA256SUMS.txt.sig against the public key hex:
    python scripts/sign_release.py verify --pubkey <64-hex-chars> --in dist/SHA256SUMS.txt --sig dist/SHA256SUMS.txt.sig
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from abso.core import ed25519  # noqa: E402
from abso.core.updater import parse_ed25519_signature  # noqa: E402

_HEX32_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _is_inside_git_repo(path: Path) -> bool:
    """Return True if *path* lies inside any git working tree or repository."""
    resolved = Path(os.path.abspath(str(path)))
    for ancestor in (resolved, *resolved.parents):
        if (ancestor / ".git").exists():
            return True
    try:
        resolved.relative_to(REPO_ROOT.resolve())
        return True
    except ValueError:
        return False


def _restrict_private_key_acl(key_path: Path) -> None:
    """Best-effort restriction of private key file permissions to the current user."""
    if sys.platform != "win32":
        os.chmod(key_path, 0o600)
        return

    icacls = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "icacls.exe"
    username = os.environ.get("USERNAME", "").strip()
    if not icacls.is_file() or not username:
        return
    domain = os.environ.get("USERDOMAIN", "").strip()
    principal = f"{domain}\\{username}" if domain else username
    subprocess.run(
        [
            str(icacls),
            str(key_path),
            "/inheritance:r",
            "/grant:r",
            f"{principal}:F",
            "*S-1-5-18:F",
        ],
        capture_output=True,
        check=False,
        timeout=10,
    )


def _load_seed(key_path: Path) -> bytes:
    if not key_path.is_file():
        raise FileNotFoundError(f"Private key file not found: {key_path}")
    raw = key_path.read_bytes()
    if len(raw) == 32:
        return raw
    text = raw.decode("ascii").strip()
    if not _HEX32_RE.match(text):
        raise ValueError(
            f"Private key file {key_path} must contain a 64-character hex seed or 32 raw bytes"
        )
    return bytes.fromhex(text)


def _cmd_keygen(args: argparse.Namespace) -> int:
    out_path = Path(args.out).expanduser()
    if _is_inside_git_repo(out_path):
        print(
            f"ERROR: Refusing to write a private signing key inside a git repository: {out_path}",
            file=sys.stderr,
        )
        return 2
    if out_path.exists() and not args.force:
        print(
            f"ERROR: Refusing to overwrite existing key file: {out_path} (pass --force to replace)",
            file=sys.stderr,
        )
        return 2

    seed, pubkey = ed25519.generate_keypair()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(seed.hex() + "\n", encoding="ascii")
    _restrict_private_key_acl(out_path)

    print(f"Private key written to: {out_path} (keep offline / never commit)")
    print("Public key hex (paste into UPDATE_SIGNING_PUBLIC_KEY_HEX in abso/core/updater.py):")
    print(pubkey.hex())
    return 0


def _cmd_sign(args: argparse.Namespace) -> int:
    key_path = Path(args.key).expanduser()
    in_path = Path(args.input_file)
    out_path = Path(args.out) if args.out else in_path.with_name(f"{in_path.name}.sig")

    seed = _load_seed(key_path)
    payload = in_path.read_bytes()
    signature = ed25519.sign(seed, payload)
    pubkey = ed25519.public_key_from_seed(seed)
    if not ed25519.verify(pubkey, payload, signature):
        print("ERROR: Internal self-verification of generated signature failed", file=sys.stderr)
        return 1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(signature.hex() + "\n", encoding="ascii")
    print(f"Signed {in_path} -> {out_path}")
    print(f"Verified with public key: {pubkey.hex()}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    pubkey_hex = args.pubkey.strip()
    if not _HEX32_RE.match(pubkey_hex):
        print("ERROR: --pubkey must be 64 hex characters (32-byte Ed25519 public key)", file=sys.stderr)
        return 2
    in_path = Path(args.input_file)
    sig_path = Path(args.sig) if args.sig else in_path.with_name(f"{in_path.name}.sig")
    signature = parse_ed25519_signature(sig_path.read_bytes())
    if signature is None:
        print(f"ERROR: Could not parse Ed25519 signature from {sig_path}", file=sys.stderr)
        return 1
    ok = ed25519.verify(bytes.fromhex(pubkey_hex), in_path.read_bytes(), signature)
    if not ok:
        print(f"INVALID signature for {in_path}", file=sys.stderr)
        return 1
    print(f"VALID signature for {in_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Ed25519 release signing helper for computa SHA256SUMS.txt."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("keygen", help="Generate a new Ed25519 release keypair outside git.")
    p_gen.add_argument("--out", required=True, help="Output path for the private key seed file.")
    p_gen.add_argument("--force", action="store_true", help="Overwrite an existing key file.")
    p_gen.set_defaults(func=_cmd_keygen)

    p_sign = sub.add_parser("sign", help="Sign SHA256SUMS.txt and write SHA256SUMS.txt.sig.")
    p_sign.add_argument("--key", required=True, help="Path to the private key seed file.")
    p_sign.add_argument("--in", dest="input_file", required=True, help="Input file (SHA256SUMS.txt).")
    p_sign.add_argument("--out", default=None, help="Output signature path (default: <in>.sig).")
    p_sign.set_defaults(func=_cmd_sign)

    p_ver = sub.add_parser("verify", help="Verify a signature against a public key hex.")
    p_ver.add_argument("--pubkey", required=True, help="64-character hex Ed25519 public key.")
    p_ver.add_argument("--in", dest="input_file", required=True, help="Input file (SHA256SUMS.txt).")
    p_ver.add_argument("--sig", default=None, help="Signature file (default: <in>.sig).")
    p_ver.set_defaults(func=_cmd_verify)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
