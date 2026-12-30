#!/usr/bin/env python3
"""
Sandbox entrypoint: validate PREDICTED.json and copy to output directory.
No network, no secrets. stdlib only.
"""
import os
import json
import sys
import hashlib
import base64
import binascii
from pathlib import Path


def find_repo_root() -> Path:
    """Find the repository root containing PREDICTED.json."""
    cwd = Path.cwd()
    for parent in [cwd] + list(cwd.parents):
        if (parent / "PREDICTED.json").exists():
            return parent
    raise FileNotFoundError("PREDICTED.json not found in cwd or parent directories")


def find_output_dir() -> Path:
    """Determine output directory from env or fallback."""
    # MAKEFUN_BOT_DIR or MAKEFUN_OUTPUT_DIR override
    for env_var in ("MAKEFUN_BOT_DIR", "MAKEFUN_OUTPUT_DIR"):
        val = os.environ.get(env_var)
        if val:
            p = Path(val)
            p.mkdir(parents=True, exist_ok=True)
            return p
    # /bot fallback (sandbox)
    bot_dir = Path("/bot")
    if bot_dir.exists():
        return bot_dir / "output"
    # repo-local fallback
    repo_root = find_repo_root()
    out = repo_root / "output"
    out.mkdir(parents=True, exist_ok=True)
    return out


def load_predicted_json(repo_root: Path) -> dict:
    """Load and parse PREDICTED.json."""
    path = repo_root / "PREDICTED.json"
    with open(path, "r") as f:
        return json.load(f)


def validate_handle(data: dict) -> None:
    """Validate handle matches asep-options-steady."""
    handle = data.get("handle")
    if handle != "asep-options-steady":
        raise ValueError(f"Invalid handle: {handle!r}, expected 'asep-options-steady'")


def validate_nonce_format(data: dict) -> None:
    """Validate order.client_order_id is mf1:<40 base32> format."""
    order = data.get("order", {})
    client_order_id = order.get("client_order_id", "")
    if not client_order_id.startswith("mf1:"):
        raise ValueError(f"client_order_id must start with 'mf1:', got {client_order_id!r}")
    nonce = client_order_id[4:]
    if len(nonce) != 40:
        raise ValueError(f"nonce must be 40 chars, got {len(nonce)}")
    # Validate base32 (Crockford's base32: 0-9, A-V except I, L, O)
    try:
        base64.b32decode(nonce.upper() + "=" * (-len(nonce) % 8), casefold=True, map01=None)
    except (binascii.Error, ValueError) as e:
        raise ValueError(f"nonce is not valid base32: {e}")


def compute_body_hash(order: dict) -> bytes:
    """Compute SHA-256 of canonical order body (matching receipt.body_hash)."""
    # Canonical JSON: sorted keys, no whitespace, utf-8
    canonical = json.dumps(order, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(canonical).digest()


def validate_receipt_signature(data: dict) -> None:
    """Validate receipt.signature matches the order body hash."""
    order = data.get("order", {})
    receipt = data.get("receipt", {})

    body_hash_hex = receipt.get("body_hash")
    if not body_hash_hex:
        raise ValueError("receipt.body_hash missing")

    # Verify body_hash matches computed hash
    computed_hash = compute_body_hash(order)
    computed_hex = computed_hash.hex()
    if computed_hex != body_hash_hex:
        raise ValueError(f"body_hash mismatch: computed {computed_hex}, receipt {body_hash_hex}")

    # Verify signature format (base64)
    signature_b64 = receipt.get("signature")
    if not signature_b64:
        raise ValueError("receipt.signature missing")
    try:
        sig_bytes = base64.b64decode(signature_b64)
    except binascii.Error as e:
        raise ValueError(f"signature not valid base64: {e}")

    # Note: Full Ed25519 verification would require the public key.
    # The receipt includes key_id but not the public key in this JSON.
    # We validate the signature is well-formed base64 and body_hash matches.
    if len(sig_bytes) != 64:
        raise ValueError(f"signature must be 64 bytes (Ed25519), got {len(sig_bytes)}")


def validate_predicted_json(data: dict) -> None:
    """Run all validation checks on PREDICTED.json."""
    validate_handle(data)
    validate_nonce_format(data)
    validate_receipt_signature(data)


def copy_to_output(repo_root: Path, output_dir: Path) -> Path:
    """Copy PREDICTED.json to output directory."""
    src = repo_root / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
        fdst.write(fsrc.read())
    return dst


def main() -> int:
    try:
        repo_root = find_repo_root()
        output_dir = find_output_dir()

        data = load_predicted_json(repo_root)
        validate_predicted_json(data)

        dst = copy_to_output(repo_root, output_dir)
        print(f"OK: PREDICTED.json validated and copied to {dst}")
        return 0
    except Exception as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())