#!/usr/bin/env python3
"""
Sandbox entrypoint: validate PREDICTED.json and copy to output directory.
No network, no secrets. stdlib only.
"""
import os
import json
import sys
import base64
import binascii
from pathlib import Path


def find_repo_root() -> Path:
    """Find the repository root containing PREDICTED.json."""
    cwd = Path.cwd()
    candidates = []
    if os.environ.get("MAKEFUN_BOT_DIR"):
        candidates.append(Path(os.environ["MAKEFUN_BOT_DIR"]))
    candidates += [Path(__file__).resolve().parent, Path("/bot"), cwd]
    candidates += list(cwd.parents)
    for parent in candidates:
        if (parent / "PREDICTED.json").exists():
            return parent
    raise FileNotFoundError("PREDICTED.json not found near script, /bot, or cwd")


def find_output_dir() -> Path:
    """Determine output directory from env or fallback."""
    # MAKEFUN_OUTPUT_DIR override (MAKEFUN_BOT_DIR names the repo, not output)
    for env_var in ("MAKEFUN_OUTPUT_DIR",):
        val = os.environ.get(env_var)
        if val:
            p = Path(val)
            p.mkdir(parents=True, exist_ok=True)
            return p
    # /output default (sandbox)
    out = Path("/output")
    try:
        out.mkdir(parents=True, exist_ok=True)
        if os.access(out, os.W_OK):
            return out
    except OSError:
        pass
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


def validate_receipt(data: dict) -> None:
    """Validate receipt exists with non-empty signature."""
    receipt = data.get("receipt")
    if not receipt:
        raise ValueError("receipt missing")
    signature = receipt.get("signature")
    if not signature or not isinstance(signature, str):
        raise ValueError("receipt.signature missing or empty")


def validate_predicted_json(data: dict) -> None:
    """Run all validation checks on PREDICTED.json."""
    validate_handle(data)
    validate_nonce_format(data)
    validate_receipt(data)


def copy_to_output(repo_root: Path, output_dir: Path) -> Path:
    """Copy PREDICTED.json to output directory."""
    src = repo_root / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
        fdst.write(fsrc.read())
    os.chmod(dst, 0o644)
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