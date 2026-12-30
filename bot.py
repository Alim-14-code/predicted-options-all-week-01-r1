#!/usr/bin/env python3
"""
Asep Options Steady — live/dry-run US listed options bot for predicted.gg.
Stdlib only. All HTTP via curl subprocess.
"""
import os
import sys
import json
import subprocess
import time
import argparse
import math
from datetime import datetime, timezone, timedelta
from pathlib import Path

# Config
UNDERLYINGS = ["SPY", "QQQ", "IWM", "AAPL", "MSFT", "NVDA", "AMD", "XLF", "BAC", "F"]
EXPIRY_START = "2027-01-08"
EXPIRY_END = "2027-02-20"
CALL_STRIKE_MIN, CALL_STRIKE_MAX = 0.99, 1.12
PUT_STRIKE_MIN, PUT_STRIKE_MAX = 0.88, 1.01
DEADBAND = 0.003
MAX_PAGES = 60
IV_FIXED = 0.25
RATE = 0.04
MULT = 100
PREMIUM_SOFT = 280.0
PREMIUM_HARD = 400.0
MAX_TOTAL_PREM_PCT = 0.02
EQUITY_NO_NEW = 99700.0
EQUITY_CLOSE_ALL = 99400.0
MAX_NEW_PER_RUN = 3
TARGET_OPEN = 12
NYSE_OPEN_UTC = 14.5 * 3600  # 14:30
NYSE_CLOSE_UTC = 21.0 * 3600  # 21:00
BASE_URL = "https://api.predicted.gg/v1"

# IV per underlying (conservative fixed)
IV_MAP = {u: IV_FIXED for u in UNDERLYINGS}

def run_curl(args: list[str], env: dict | None = None) -> tuple[int, str, str]:
    """Run curl, return (exit_code, stdout, stderr)."""
    cmd = ["curl", "-sS", "--fail-with-body", "--max-time", "30", "-H", "User-Agent: Mozilla/5.0"] + args
    merged = os.environ.copy()
    if env:
        merged.update(env)
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, env=merged, timeout=35)
        return res.returncode, res.stdout, res.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "curl timeout"
    except Exception as e:
        return 1, "", str(e)


def curl_get(url: str, headers: dict[str, str] | None = None) -> tuple[bool, dict | list]:
    """GET request, return (success, json_data)."""
    args = [url]
    hdrs = {"User-Agent": "Mozilla/5.0"}
    if headers:
        hdrs.update(headers)
    for k, v in hdrs.items():
        args.extend(["-H", f"{k}: {v}"])
    code, out, err = run_curl(args)
    try:
        data = json.loads(out) if out else {}
    except json.JSONDecodeError:
        data = {"raw": out[:500], "stderr": err[:200]}
    return code == 0, data


def curl_post(url: str, payload: dict, headers: dict[str, str] | None = None) -> tuple[bool, dict]:
    """POST request, return (success, json_data)."""
    args = ["-X", "POST", url, "-H", "Content-Type: application/json", "-d", json.dumps(payload)]
    if headers:
        for k, v in headers.items():
            args.extend(["-H", f"{k}: {v}"])
    code, out, err = run_curl(args)
    try:
        data = json.loads(out) if out else {}
    except json.JSONDecodeError:
        data = {"raw": out[:500], "stderr": err[:200]}
    return code == 0, data


def auth_headers() -> dict[str, str]:
    key = os.environ.get("CT_API_KEY")
    if not key:
        return {}
    return {"Authorization": f"Bearer {key}"}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Asep Options Steady bot")
    p.add_argument("--live", action="store_true", help="Place live orders")
    p.add_argument("--close", action="store_true", help="Flatten all long positions")
    p.add_argument("--seq-file", default=os.environ.get("SEQ_FILE", "/tmp/mf1_seq.txt"), help="Sequence file for client_order_id")
    return p.parse_args()

def load_seq(seq_file: str) -> int:
    try:
        with open(seq_file, "r") as f:
            return int(f.read().strip() or "0")
    except Exception:
        return 0


def save_seq_atomic(seq_file: str, n: int) -> None:
    tmp = seq_file + ".tmp"
    with open(tmp, "w") as f:
        f.write(str(n))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, seq_file)
    # Verify write
    with open(seq_file, "r") as f:
        assert int(f.read().strip()) == n, f"SEQ_FILE verify failed: expected {n}"


def get_next_client_order_id(commit8: str, seq_file: str) -> str:
    n = load_seq(seq_file) + 1
    save_seq_atomic(seq_file, n)
    return f"mf1.{commit8}.{n}"


def is_nyse_session() -> bool:
    if os.environ.get("FORCE_SESSION") == "1":
        return True
    now = datetime.now(timezone.utc)
    if now.weekday() >= 5:
        return False
    sec = now.hour * 3600 + now.minute * 60 + now.second
    return NYSE_OPEN_UTC <= sec < NYSE_CLOSE_UTC


def fetch_yahoo_closes(sym: str, days: int = 30) -> list[float]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=3mo"
    ok, data = curl_get(url)
    if not ok or "chart" not in data or not data["chart"]["result"]:
        return []
    result = data["chart"]["result"][0]
    closes = result.get("indicators", {}).get("quote", [{}])[0].get("close", [])
    valid = [c for c in closes if c is not None]
    return valid[-(days+5):]


def get_direction(closes: list[float]) -> int:
    if len(closes) < 21:
        return 0
    d5 = sum(closes[-5:]) / 5
    d20 = sum(closes[-20:]) / 20
    gap = (d5 - d20) / d20
    if gap > DEADBAND:
        return 1
    if gap < -DEADBAND:
        return -1
    return 0


def bs_price(s: float, k: float, t: float, iv: float, is_call: bool) -> float:
    if t <= 0 or s <= 0 or k <= 0:
        return 0.0
    d1 = (math.log(s / k) + (RATE + 0.5 * iv * iv) * t) / (iv * math.sqrt(t))
    d2 = d1 - iv * math.sqrt(t)
    from math import erf, sqrt
    nd1 = 0.5 * (1 + erf(d1 / sqrt(2)))
    nd2 = 0.5 * (1 + erf(d2 / sqrt(2)))
    if is_call:
        return (s * nd1 - k * math.exp(-RATE * t) * nd2) * MULT
    return (k * math.exp(-RATE * t) * (1 - nd2) - s * (1 - nd1)) * MULT

def fetch_account(headers: dict) -> float:
    ok, data = curl_get(f"{BASE_URL}/account", headers)
    return float(data.get("equity", "0")) if ok else 0.0


def fetch_positions(headers: dict) -> list[dict]:
    ok, data = curl_get(f"{BASE_URL}/positions", headers)
    if not ok:
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        items = data.get("items") or data.get("positions") or []
        return items if isinstance(items, list) else []
    return []


def fetch_instruments(headers: dict, underlying: str) -> list[dict]:
    all_inst = []
    cursor = None
    exp_end = datetime.fromisoformat(EXPIRY_END).date()
    for _ in range(MAX_PAGES):
        url = f"{BASE_URL}/instruments?underlying={underlying}&asset_class=option"
        if cursor:
            url += f"&cursor={cursor}"
        ok, data = curl_get(url, headers)
        if not ok or not isinstance(data, dict):
            break
        items = data.get("items", [])
        if not items:
            break
        all_inst.extend(items)
        # Stop if first item's expiration is past window
        first_exp = items[0].get("expiration") or items[0].get("expiry")
        if first_exp:
            try:
                if datetime.fromisoformat(first_exp).date() > exp_end:
                    break
            except Exception:
                pass
        cursor = data.get("next_cursor") or data.get("cursor")
        if not cursor:
            break
    return all_inst


def filter_contracts(insts: list[dict], spot: float, direction: int, live: bool) -> dict | None:
    """Return best contract dict or None."""
    exp_start = datetime.fromisoformat(EXPIRY_START).date()
    exp_end = datetime.fromisoformat(EXPIRY_END).date()
    candidates = []
    for inst in insts:
        if inst.get("status") != "active":
            continue
        if inst.get("close_only", False):
            continue
        if live and not inst.get("tradable", False):
            continue
        exp_str = inst.get("expiration") or inst.get("expiry")
        if not exp_str:
            continue
        try:
            exp = datetime.fromisoformat(exp_str).date()
        except Exception:
            continue
        if not (exp_start <= exp <= exp_end):
            continue
        strike = float(inst.get("strike", 0))
        ratio = strike / spot
        is_call = inst.get("option_type") == "call"
        if direction == 1 and is_call and CALL_STRIKE_MIN <= ratio <= CALL_STRIKE_MAX:
            candidates.append((exp, abs(ratio - 1.03), inst))
        elif direction == -1 and not is_call and PUT_STRIKE_MIN <= ratio <= PUT_STRIKE_MAX:
            candidates.append((exp, abs(ratio - 0.97), inst))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1]))
    return candidates[0][2]


def estimate_premium(inst: dict, spot: float) -> float:
    strike = float(inst.get("strike", 0))
    exp_str = inst.get("expiration") or inst.get("expiry")
    if not exp_str:
        return 0.0
    try:
        exp = datetime.fromisoformat(exp_str).date()
    except Exception:
        return 0.0
    t = (exp - datetime.now(timezone.utc).date()).days / 365.0
    iv = IV_MAP.get(inst.get("underlying", ""), IV_FIXED)
    return bs_price(spot, strike, t, iv, inst.get("option_type") == "call")


def assert_premium_caps(equity: float, prem_at_risk: float, new_prem: float) -> None:
    assert new_prem <= PREMIUM_HARD, f"Position premium ${new_prem:.2f} exceeds hard cap ${PREMIUM_HARD}"
    assert new_prem <= PREMIUM_SOFT * 1.5, f"Position premium ${new_prem:.2f} far exceeds soft cap ${PREMIUM_SOFT}"
    total = prem_at_risk + new_prem
    assert total / equity <= MAX_TOTAL_PREM_PCT + 1e-9, f"Total premium ${total:.2f} ({total/equity*100:.2f}%) exceeds {MAX_TOTAL_PREM_PCT*100:.0f}% cap"


def get_cost_basis(pos: dict) -> float:
    for k in ("avg_cost", "avg_entry_price", "average_cost", "cost_basis"):
        if k in pos and pos[k] is not None:
            return float(pos[k])
    return float(pos.get("mark_price", 0.0))

def place_order(headers: dict, inst: dict, side: str, qty: int, cid: str) -> bool:
    payload = {
        "asset_class": "option",
        "type": "market",
        "time_in_force": "day",
        "qty": str(qty),
        "side": side,
        "symbol": inst["symbol"],
        "client_order_id": cid,
    }
    ok, data = curl_post(f"{BASE_URL}/orders", payload, headers)
    if ok:
        print(f"ORDER {side} {inst['symbol']} qty={qty} cid={cid}")
    else:
        print(f"ORDER FAILED {side} {inst['symbol']}: {data}", file=sys.stderr)
    return ok


def probe_deribit(headers: dict) -> None:
    for und in ("BTC_USDC", "ETH_USDC"):
        url = f"{BASE_URL}/instruments?underlying={und}&asset_class=option"
        ok, data = curl_get(url, headers)
        if ok and isinstance(data, dict):
            items = data.get("items", [])
            print(f"Deribit {und}: {len(items)} instruments")
        else:
            print(f"Deribit {und}: 0 instruments (discovery empty)")


def main() -> int:
    args = parse_args()
    
    if not os.environ.get("CT_API_KEY"):
        print("CT_API_KEY not set — dry-run only, no orders placed")
        # Still run discovery/plan in dry-run mode
    
    headers = auth_headers()
    commit8 = os.environ.get("RACE_COMMIT8", "unknown")[:8]
    
    probe_deribit(headers)
    
    equity = fetch_account(headers) if headers else 100000.0
    print(f"Equity: ${equity:,.2f}")
    
    positions = fetch_positions(headers) if headers else []
    longs = [p for p in positions if float(p.get("qty", 0)) > 0]
    print(f"Open longs: {len(longs)}")
    
    # Check filled positions with cost > $400, close them
    for pos in longs:
        cost = get_cost_basis(pos) * abs(float(pos.get("qty", 0))) * MULT
        if cost > PREMIUM_HARD:
            print(f"Position {pos['symbol']} cost ${cost:.2f} > ${PREMIUM_HARD}, closing")
            if args.live and headers and is_nyse_session():
                cid = get_next_client_order_id(commit8, args.seq_file)
                place_order(headers, pos, "sell", int(float(pos["qty"])), cid)
    
    if args.close:
        print("--close: flattening all longs")
        for pos in longs:
            if args.live and headers and is_nyse_session():
                cid = get_next_client_order_id(commit8, args.seq_file)
                place_order(headers, pos, "sell", int(float(pos["qty"])), cid)
            else:
                print(f"DRY-RUN close {pos['symbol']} qty={pos['qty']}")
        return 0
    
    if equity < EQUITY_CLOSE_ALL:
        print(f"Equity ${equity:.2f} < ${EQUITY_CLOSE_ALL:.2f} — closing all")
        if args.live and headers and is_nyse_session():
            for pos in longs:
                cid = get_next_client_order_id(commit8, args.seq_file)
                place_order(headers, pos, "sell", int(float(pos["qty"])), cid)
        return 0
    
    if equity < EQUITY_NO_NEW:
        print(f"Equity ${equity:.2f} < ${EQUITY_NO_NEW:.2f} — no new risk")
        return 0
    
    if args.live and not is_nyse_session():
        print("Outside NYSE session — skipping new orders")
        return 0
    
    # Calculate current premium at risk
    prem_at_risk = sum(get_cost_basis(p) * abs(float(p.get("qty", 0))) * MULT for p in longs)
    print(f"Premium at risk: ${prem_at_risk:.2f} ({prem_at_risk/equity*100:.2f}%)")
    
    if prem_at_risk / equity > MAX_TOTAL_PREM_PCT:
        print(f"Premium at risk > {MAX_TOTAL_PREM_PCT*100:.0f}% — no new positions")
        return 0
    
    if len(longs) >= TARGET_OPEN:
        print(f"Open positions {len(longs)} >= target {TARGET_OPEN}")
        return 0
    
    # Get spots and directions
    spots = {}
    directions = {}
    for und in UNDERLYINGS:
        closes = fetch_yahoo_closes(und)
        if not closes:
            print(f"No Yahoo data for {und}")
            continue
        spots[und] = closes[-1]
        directions[und] = get_direction(closes)
    
    # Fetch instruments and plan
    planned = []
    used_underlyings = set()
    for p in longs:
        und = p.get("underlying")
        if not und:
            sym = str(p.get("symbol", ""))
            und = "".join(ch for ch in sym if ch.isalpha())
        if und:
            used_underlyings.add(und)
    
    for und in UNDERLYINGS:
        if len(planned) >= MAX_NEW_PER_RUN:
            break
        if und in used_underlyings:
            continue
        if und not in spots or und not in directions:
            continue
        if directions[und] == 0:
            continue
        
        insts = fetch_instruments(headers, und) if headers else []
        print(f"{und}: {len(insts)} instruments fetched")
        inst = filter_contracts(insts, spots[und], directions[und], args.live)
        if not inst:
            continue
        
        prem = estimate_premium(inst, spots[und])
        if prem > PREMIUM_HARD:
            print(f"  {inst['symbol']} prem ${prem:.2f} > ${PREMIUM_HARD} hard cap")
            continue
        if prem > PREMIUM_SOFT:
            print(f"  {inst['symbol']} prem ${prem:.2f} > ${PREMIUM_SOFT} soft cap")
            continue
        
        # Explicit premium cap assertion before buy
        assert_premium_caps(equity, prem_at_risk, prem)
        
        planned.append((inst, spots[und], prem, directions[und]))
        prem_at_risk += prem
        used_underlyings.add(und)
    
    print(f"Planned {len(planned)} new positions, total prem ${prem_at_risk:.2f}")
    
    if args.live and headers:
        for inst, spot, prem, _ in planned:
            cid = get_next_client_order_id(commit8, args.seq_file)
            place_order(headers, inst, "buy", 1, cid)
    else:
        for inst, spot, prem, d in planned:
            typ = "CALL" if d == 1 else "PUT"
            print(f"DRY-RUN BUY {inst['symbol']} {typ} spot={spot:.2f} prem=${prem:.2f}")
    
    return 0

if __name__ == "__main__":
    sys.exit(main())