#!/usr/bin/env python3
"""
Attempt to create a CLOB API key registered to the deposit wallet (DW).

Uses the Solady ERC-7739 TypedDataSign trailer format for the L1 auth signature.
This mirrors what MetaMask does when the Polymarket frontend creates a DW API key:
  - The outer domain is the ClobAuth domain (the "app domain")
  - The TypedDataSign wrapper embeds the DW's domain params
  - The EOA signs the TypedDataSign digest
  - The CLOB (or DW.isValidSignature) reconstructs and verifies

If this returns {"apiKey":...,"secret":...,"passphrase":...}, update .env immediately.
"""
import sys, os, time, json, requests
sys.path.insert(0, '.')
from dotenv import load_dotenv; load_dotenv(override=True)

from eth_account import Account
from eth_abi import encode as abi_encode
from eth_utils import keccak

# ── Config ─────────────────────────────────────────────────────────────────────
PRIVATE_KEY = os.getenv("POLY_PRIVATE_KEY", "")
EOA         = os.getenv("POLY_WALLET_ADDRESS", "")
DW          = os.getenv("POLY_DEPOSIT_WALLET", "").strip()
CHAIN_ID    = 137
CLOB        = "https://clob.polymarket.com"

assert PRIVATE_KEY, "POLY_PRIVATE_KEY not set"
assert DW,          "POLY_DEPOSIT_WALLET not set"

print("=" * 60)
print("CREATE DW-REGISTERED CLOB API KEY (ERC-7739)")
print("=" * 60)
print(f"EOA: {EOA}")
print(f"DW:  {DW}")
print()

MSG_TO_SIGN = "This message attests that I control the given wallet"

# ── ClobAuth type & domain ─────────────────────────────────────────────────────
CLOB_AUTH_TYPE_STRING = (
    "ClobAuth(address address,string timestamp,uint256 nonce,string message)"
)
CLOB_AUTH_DOMAIN_TYPE_STRING = (
    "EIP712Domain(string name,string version,uint256 chainId)"
)

CLOB_AUTH_TYPE_HASH         = keccak(text=CLOB_AUTH_TYPE_STRING)
CLOB_AUTH_DOMAIN_TYPE_HASH  = keccak(text=CLOB_AUTH_DOMAIN_TYPE_STRING)

def clob_domain_separator():
    return keccak(
        primitive=abi_encode(
            ["bytes32", "bytes32", "bytes32", "uint256"],
            [
                CLOB_AUTH_DOMAIN_TYPE_HASH,
                keccak(text="ClobAuthDomain"),
                keccak(text="1"),
                CHAIN_ID,
            ],
        )
    )

def clob_auth_struct_hash(address: str, ts: int, nonce: int) -> bytes:
    return keccak(
        primitive=abi_encode(
            ["bytes32", "address", "bytes32", "uint256", "bytes32"],
            [
                CLOB_AUTH_TYPE_HASH,
                address,
                keccak(text=str(ts)),
                nonce,
                keccak(text=MSG_TO_SIGN),
            ],
        )
    )

# ── Standard L1 auth (EOA) ─────────────────────────────────────────────────────
def make_standard_l1_headers(address: str, ts: int, nonce: int = 0) -> dict:
    """Standard ClobAuth: POLY_ADDRESS=address, signed by EOA."""
    app_sep   = clob_domain_separator()
    struct_h  = clob_auth_struct_hash(address, ts, nonce)
    digest    = keccak(primitive=b"\x19\x01" + app_sep + struct_h)
    sig       = Account._sign_hash(digest, private_key=PRIVATE_KEY)
    return {
        "POLY_ADDRESS":   address,
        "POLY_SIGNATURE": "0x" + sig.signature.hex(),
        "POLY_TIMESTAMP": str(ts),
        "POLY_NONCE":     str(nonce),
    }

# ── ERC-7739 TypedDataSign L1 auth ─────────────────────────────────────────────
# TypedDataSign type includes DW domain fields (same as order signing).
TYPED_DATA_SIGN_TYPE_STRING = (
    f"TypedDataSign(ClobAuth contents,string name,string version,"
    f"uint256 chainId,address verifyingContract,bytes32 salt)"
    f"{CLOB_AUTH_TYPE_STRING}"
)
TYPED_DATA_SIGN_TYPE_HASH = keccak(text=TYPED_DATA_SIGN_TYPE_STRING)

DW_DOMAIN_TYPE_HASH      = keccak(text="EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)")
DW_NAME_HASH             = keccak(text="DepositWallet")
DW_VERSION_HASH          = keccak(text="1")
DW_DOMAIN_SALT           = bytes(32)

def dw_domain_separator(dw_addr: str) -> bytes:
    return keccak(
        primitive=abi_encode(
            ["bytes32", "bytes32", "bytes32", "uint256", "address"],
            [DW_DOMAIN_TYPE_HASH, DW_NAME_HASH, DW_VERSION_HASH, CHAIN_ID, dw_addr],
        )
    )

def make_erc7739_l1_headers(dw_addr: str, ts: int, nonce: int = 0) -> dict:
    """ERC-7739 ClobAuth: POLY_ADDRESS=DW, Solady trailer format signed by EOA."""
    app_sep    = clob_domain_separator()
    struct_h   = clob_auth_struct_hash(dw_addr, ts, nonce)

    tds_struct_hash = keccak(
        primitive=abi_encode(
            ["bytes32", "bytes32", "bytes32", "bytes32", "uint256", "address", "bytes32"],
            [
                TYPED_DATA_SIGN_TYPE_HASH,
                struct_h,
                DW_NAME_HASH,
                DW_VERSION_HASH,
                CHAIN_ID,
                dw_addr,
                DW_DOMAIN_SALT,
            ],
        )
    )
    digest     = keccak(primitive=b"\x19\x01" + app_sep + tds_struct_hash)
    inner_sig  = Account._sign_hash(digest, private_key=PRIVATE_KEY)
    inner_hex  = inner_sig.signature.hex()

    contents_type     = CLOB_AUTH_TYPE_STRING.encode("utf-8").hex()
    contents_type_len = len(CLOB_AUTH_TYPE_STRING).to_bytes(2, "big").hex()

    full_sig = (
        "0x"
        + inner_hex
        + app_sep.hex()
        + struct_h.hex()
        + contents_type
        + contents_type_len
    )
    return {
        "POLY_ADDRESS":   dw_addr,
        "POLY_SIGNATURE": full_sig,
        "POLY_TIMESTAMP": str(ts),
        "POLY_NONCE":     str(nonce),
    }

# ── Try each approach ──────────────────────────────────────────────────────────
ts = int(time.time())

def try_headers(label, headers, also_derive=True):
    print(f"--- {label} ---")
    print(f"  POLY_ADDRESS: {headers['POLY_ADDRESS']}")
    print(f"  POLY_SIGNATURE[:20]: {headers['POLY_SIGNATURE'][:20]}...")

    r = requests.post(f"{CLOB}/auth/api-key", headers=headers, timeout=10)
    print(f"  POST /auth/api-key status: {r.status_code}")
    try:
        body = r.json()
    except Exception:
        body = r.text
    print(f"  Response: {json.dumps(body)[:300] if isinstance(body, (dict,list)) else body[:300]}")

    if r.status_code == 200 and isinstance(body, dict) and "apiKey" in body:
        print()
        print("  *** SUCCESS! API key created! ***")
        print(f"  POLY_API_KEY        = {body['apiKey']}")
        print(f"  POLY_API_SECRET     = {body.get('secret','')}")
        print(f"  POLY_API_PASSPHRASE = {body.get('passphrase','')}")
        sys.exit(0)

    if also_derive:
        print(f"  Trying GET /auth/derive-api-key ...")
        r2 = requests.get(f"{CLOB}/auth/derive-api-key", headers=headers, timeout=10)
        print(f"  GET /auth/derive-api-key status: {r2.status_code}")
        try:
            body2 = r2.json()
        except Exception:
            body2 = r2.text
        print(f"  Response: {json.dumps(body2)[:300] if isinstance(body2, (dict,list)) else body2[:300]}")
        if r2.status_code == 200 and isinstance(body2, dict) and "apiKey" in body2:
            print()
            print("  *** SUCCESS (derived)! ***")
            print(f"  POLY_API_KEY        = {body2['apiKey']}")
            print(f"  POLY_API_SECRET     = {body2.get('secret','')}")
            print(f"  POLY_API_PASSPHRASE = {body2.get('passphrase','')}")
            sys.exit(0)
    print()

# Check current relayer state first
print("--- Relayer deployed status ---")
for qtype in ["", "WALLET", "WALLET-CREATE"]:
    url = f"https://relayer-v2.polymarket.com/deployed?address={DW}" + (f"&type={qtype}" if qtype else "")
    try:
        rr = requests.get(url, timeout=8)
        print(f"  /deployed?address=DW{'&type='+qtype if qtype else ''}: {rr.json()}")
    except Exception as e:
        print(f"  Error: {e}")
print()

# Approach 1: Standard, POLY_ADDRESS=EOA (existing known key)
try_headers("1. Standard ClobAuth, POLY_ADDRESS=EOA (nonce=0)", make_standard_l1_headers(EOA, ts, 0))

# Approach 2: Standard, POLY_ADDRESS=DW -- WALLET registration may allow this
try_headers("2. Standard ClobAuth, POLY_ADDRESS=DW (nonce=0)", make_standard_l1_headers(DW, ts, 0))

# Approach 3: Standard, POLY_ADDRESS=DW, nonces 1/2/3
for nonce in [1, 2, 3]:
    try_headers(f"3. Standard ClobAuth, POLY_ADDRESS=DW (nonce={nonce})", make_standard_l1_headers(DW, ts, nonce))

# Approach 4: ERC-7739, POLY_ADDRESS=DW
try_headers("4. ERC-7739 ClobAuth, POLY_ADDRESS=DW (nonce=0)", make_erc7739_l1_headers(DW, ts, 0))

print("All approaches exhausted. No DW-registered key found.")
print("Next step: contact Polymarket support or check browser IndexedDB.")
