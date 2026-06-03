#!/usr/bin/env python3
"""
One-time script: derive Polymarket API credentials from your private key.
Uses py-clob-client-v2 for new deposit-wallet accounts.
Writes the credentials to .env (appends/updates existing file).
"""
import re
import sys
import requests
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import settings


def _set_env(content: str, key: str, value: str) -> str:
    pattern = rf"^{key}=.*$"
    replacement = f"{key}={value}"
    if re.search(pattern, content, re.MULTILINE):
        return re.sub(pattern, replacement, content, flags=re.MULTILINE)
    return content + f"\n{replacement}"


def _get_deposit_wallet(owner_address: str) -> str:
    """Fetch the deposit wallet address from the Polymarket CLOB API."""
    try:
        url = f"{settings.CLOB_BASE_URL}/deposit-wallet/{owner_address}"
        r = requests.get(url, timeout=10)
        if r.status_code == 200:
            data = r.json()
            addr = data.get("wallet") or data.get("address") or data.get("deposit_wallet")
            if addr:
                return addr
    except Exception:
        pass

    # Fallback: try the Gamma API profile endpoint
    try:
        url = f"{settings.GAMMA_API_URL}/profiles?address={owner_address}"
        r = requests.get(url, timeout=10)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, list) and data:
                data = data[0]
            addr = data.get("depositWallet") or data.get("deposit_wallet")
            if addr:
                return addr
    except Exception:
        pass

    return ""


def main():
    if not settings.POLY_PRIVATE_KEY:
        print("ERROR: Set POLY_PRIVATE_KEY in .env first")
        sys.exit(1)

    try:
        from py_clob_client_v2.client import ClobClient
        from py_clob_client_v2.clob_types import ApiCreds

        # Use POLY_1271 if deposit wallet is configured, else EOA (type 0)
        if settings.POLY_DEPOSIT_WALLET:
            from py_clob_client_v2 import SignatureTypeV2
            client = ClobClient(
                host=settings.CLOB_BASE_URL,
                chain_id=settings.CHAIN_ID,
                key=settings.POLY_PRIVATE_KEY,
                signature_type=SignatureTypeV2.POLY_1271,
                funder=settings.POLY_DEPOSIT_WALLET,
            )
            print("Mode: POLY_1271 (deposit wallet)")
        else:
            client = ClobClient(
                host=settings.CLOB_BASE_URL,
                chain_id=settings.CHAIN_ID,
                key=settings.POLY_PRIVATE_KEY,
                signature_type=0,
            )
            print("Mode: EOA")

        print("Deriving API credentials from private key...")
        api_creds = client.create_or_derive_api_key()

        print("\nOK - API Credentials generated:")
        print(f"  POLY_API_KEY={api_creds.api_key}")
        print(f"  POLY_API_SECRET={api_creds.api_secret}")
        print(f"  POLY_API_PASSPHRASE={api_creds.api_passphrase}")

        # Derive EOA address from private key
        from eth_account import Account
        acct = Account.from_key(settings.POLY_PRIVATE_KEY)
        owner = acct.address
        print(f"\nEOA (owner) address: {owner}")

        # Try to fetch deposit wallet
        print("Fetching deposit wallet address...")
        deposit_wallet = _get_deposit_wallet(owner)
        if deposit_wallet:
            print(f"OK - Deposit wallet: {deposit_wallet}")
        else:
            print("NOTE: Could not auto-fetch deposit wallet address.")
            print("      Find it at polymarket.com > Profile > APIs")
            print("      Then set POLY_DEPOSIT_WALLET=0x... in .env")

        # Write to .env
        env_path = Path(__file__).parent.parent / ".env"
        content = env_path.read_text() if env_path.exists() else ""

        content = _set_env(content, "POLY_API_KEY", api_creds.api_key)
        content = _set_env(content, "POLY_API_SECRET", api_creds.api_secret)
        content = _set_env(content, "POLY_API_PASSPHRASE", api_creds.api_passphrase)
        if deposit_wallet:
            content = _set_env(content, "POLY_DEPOSIT_WALLET", deposit_wallet)

        env_path.write_text(content)
        print(f"\nOK - Credentials saved to {env_path}")

        if deposit_wallet:
            print("\nAll done! Next step:")
            print("  python scripts/setup_allowances.py")
        else:
            print("\nNext steps:")
            print("  1. Set POLY_DEPOSIT_WALLET=0x... in .env")
            print("  2. python scripts/setup_allowances.py")

    except ImportError:
        print("ERROR: py-clob-client-v2 not installed. Run: pip install py-clob-client-v2")
        sys.exit(1)
    except Exception as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
