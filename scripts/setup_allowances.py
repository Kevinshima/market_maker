#!/usr/bin/env python3
"""
One-time script: approve USDC and CTF contracts for Polymarket trading.
Run this before the bot can place any orders.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware
from config import settings

# ERC-20 minimal ABI for approve()
ERC20_ABI = [
    {
        "name": "approve",
        "type": "function",
        "inputs": [
            {"name": "spender", "type": "address"},
            {"name": "amount", "type": "uint256"},
        ],
        "outputs": [{"name": "", "type": "bool"}],
        "stateMutability": "nonpayable",
    },
    {
        "name": "allowance",
        "type": "function",
        "inputs": [
            {"name": "owner", "type": "address"},
            {"name": "spender", "type": "address"},
        ],
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "name": "balanceOf",
        "type": "function",
        "inputs": [{"name": "account", "type": "address"}],
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "view",
    },
]

# CTF setApprovalForAll ABI
CTF_ABI = [
    {
        "name": "setApprovalForAll",
        "type": "function",
        "inputs": [
            {"name": "operator", "type": "address"},
            {"name": "approved", "type": "bool"},
        ],
        "outputs": [],
        "stateMutability": "nonpayable",
    },
    {
        "name": "isApprovedForAll",
        "type": "function",
        "inputs": [
            {"name": "account", "type": "address"},
            {"name": "operator", "type": "address"},
        ],
        "outputs": [{"name": "", "type": "bool"}],
        "stateMutability": "view",
    },
]

MAX_UINT256 = 2**256 - 1


def main():
    if not settings.POLY_PRIVATE_KEY:
        print("ERROR: POLY_PRIVATE_KEY not set in .env")
        sys.exit(1)

    w3 = Web3(Web3.HTTPProvider(settings.POLYGON_RPC_URL))
    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)

    if not w3.is_connected():
        print(f"ERROR: Cannot connect to Polygon RPC at {settings.POLYGON_RPC_URL}")
        sys.exit(1)

    account = w3.eth.account.from_key(settings.POLY_PRIVATE_KEY)
    eoa = account.address
    deposit_wallet = settings.POLY_DEPOSIT_WALLET.strip()
    using_deposit_wallet = bool(deposit_wallet)

    print(f"EOA (signer):     {eoa}")
    if using_deposit_wallet:
        print(f"Deposit wallet:   {deposit_wallet}")

    # ── USDC balance ──────────────────────────────────────────────────────────
    usdc = w3.eth.contract(
        address=Web3.to_checksum_address(settings.USDC_ADDRESS),
        abi=ERC20_ABI,
    )
    # For deposit wallet accounts the USDC lives in the deposit wallet, not the EOA.
    balance_wallet = deposit_wallet if using_deposit_wallet else eoa
    balance_raw = usdc.functions.balanceOf(Web3.to_checksum_address(balance_wallet)).call()
    balance_usdc = balance_raw / 1e6
    print(f"USDC Balance ({('deposit wallet' if using_deposit_wallet else 'EOA')}): {balance_usdc:.2f}")

    clob_addr = Web3.to_checksum_address(settings.CLOB_EXCHANGE_ADDRESS)

    if using_deposit_wallet:
        # Deposit wallet (POLY_1271) mode: on-chain USDC approval is handled by
        # the deposit wallet proxy contract — managed via update_balance_allowance
        # below. Direct EOA approve is meaningless here since USDC is in the proxy.
        print("NOTE: Deposit wallet mode — on-chain USDC/CTF approval is managed")
        print("      by the CLOB API (update_balance_allowance call below).")
    else:
        # EOA mode: approve USDC and CTF directly from the signing wallet.
        # ── Approve USDC → CLOB Exchange ──────────────────────────────────────
        allowance_raw = usdc.functions.allowance(eoa, clob_addr).call()
        allowance_usdc = allowance_raw / 1e6

        if allowance_usdc < 1_000_000:
            print(f"Approving USDC for CLOB Exchange ({settings.CLOB_EXCHANGE_ADDRESS})...")
            nonce = w3.eth.get_transaction_count(eoa)
            tx = usdc.functions.approve(clob_addr, MAX_UINT256).build_transaction({
                "from": eoa,
                "nonce": nonce,
                "gas": 100_000,
                "gasPrice": w3.eth.gas_price,
                "chainId": settings.CHAIN_ID,
            })
            signed = account.sign_transaction(tx)
            tx_hash = w3.eth.send_raw_transaction(signed.rawTransaction)
            w3.eth.wait_for_transaction_receipt(tx_hash)
            print(f"OK USDC approved: https://polygonscan.com/tx/{tx_hash.hex()}")
        else:
            print(f"OK USDC already approved ({allowance_usdc:.0f} USDC)")

        # ── CTF setApprovalForAll → CLOB Exchange ─────────────────────────────
        ctf = w3.eth.contract(
            address=Web3.to_checksum_address(settings.CTF_ADDRESS),
            abi=CTF_ABI,
        )
        is_approved = ctf.functions.isApprovedForAll(eoa, clob_addr).call()

        if not is_approved:
            print("Setting CTF ApprovalForAll for CLOB Exchange...")
            nonce = w3.eth.get_transaction_count(eoa)
            tx = ctf.functions.setApprovalForAll(clob_addr, True).build_transaction({
                "from": eoa,
                "nonce": nonce,
                "gas": 100_000,
                "gasPrice": w3.eth.gas_price,
                "chainId": settings.CHAIN_ID,
            })
            signed = account.sign_transaction(tx)
            tx_hash = w3.eth.send_raw_transaction(signed.rawTransaction)
            w3.eth.wait_for_transaction_receipt(tx_hash)
            print(f"OK CTF approved: https://polygonscan.com/tx/{tx_hash.hex()}")
        else:
            print("OK CTF already approved")

    # ── Sync CLOB balance cache (deposit wallet flow) ─────────────────────────
    if settings.POLY_API_KEY and settings.POLY_DEPOSIT_WALLET:
        print("Syncing CLOB balance/allowance cache...")
        try:
            from py_clob_client_v2.client import ClobClient
            from py_clob_client_v2.clob_types import ApiCreds, BalanceAllowanceParams, AssetType
            from py_clob_client_v2 import SignatureTypeV2
            creds = ApiCreds(
                api_key=settings.POLY_API_KEY,
                api_secret=settings.POLY_API_SECRET,
                api_passphrase=settings.POLY_API_PASSPHRASE,
            )
            clob = ClobClient(
                host=settings.CLOB_BASE_URL,
                chain_id=settings.CHAIN_ID,
                key=settings.POLY_PRIVATE_KEY,
                creds=creds,
                signature_type=SignatureTypeV2.POLY_1271,
                funder=settings.POLY_DEPOSIT_WALLET,
            )
            clob.update_balance_allowance(
                BalanceAllowanceParams(
                    asset_type=AssetType.COLLATERAL,
                    signature_type=int(SignatureTypeV2.POLY_1271),
                )
            )
            print("OK - CLOB balance synced")
        except Exception as exc:
            print(f"WARNING: CLOB sync failed: {exc}")
            print("         Run again after setting POLY_API_KEY and POLY_DEPOSIT_WALLET in .env")
    else:
        print("NOTE: Set POLY_API_KEY + POLY_DEPOSIT_WALLET in .env, then re-run to sync CLOB balance.")

    print("\nSetup complete! You can now run the bot.")


if __name__ == "__main__":
    main()
