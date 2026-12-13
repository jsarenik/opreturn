import time
from urllib.parse import urljoin
import requests
from embit.script import Script, Witness, p2wsh
from embit.transaction import Transaction, TransactionInput, TransactionOutput
from embit.networks import NETWORKS

# 1. Signet & HTTP Configuration
PRIMARY_API = urljoin("https://rbitcoin.space", "signet/api")
FALLBACK_API = urljoin("https://rbitcoin.space", "signet/api")
EXPLORER_TX_URL = urljoin("https://rbitcoin.space", "signet/tx/")

SOURCE_ADDRESS = "tb1qft5p2uhsdcdc3l2ua4ap5qqfg4pjaqlp250x7us7a8qqhrxrxfsqaqh7jw"
DESTINATION_ADDRESS = "tb1p4tp4l6glyr2gs94neqcpr5gha7344nfyznfkc8szkreflscsdkgqsdent4"

FEE_RATE_SAT_VB = 2.0
MAX_INPUTS_PER_TX = 1500
MAX_PAGES_TO_SCAN = 100  # Scans up to 2,500 transactions per run
MIN_INPUT_SATS = int(42 * FEE_RATE_SAT_VB) + 10

# Set to None to start from the latest block, or paste a last_txid to resume deeper in history
START_AFTER_TXID = None

# Witness script: raw 0x51 (OP_TRUE)
WITNESS_SCRIPT = Script(b"\x51")

session = requests.Session()
session.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 10; K) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/160.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
})


def is_utxo_unspent(api_base, txid, vout):
    """Verify via /outspend that the output wasn't spent in a newer transaction."""
    for base in (api_base, FALLBACK_API):
        try:
            r = session.get(f"{base}/tx/{txid}/outspend/{vout}", timeout=10)
            if r.ok:
                return not r.json().get("spent", False)
        except Exception:
            continue
    return False


def fetch_utxos_paginated(address, max_pages=100, start_after_txid=None):
    """Scan paginated transaction history and return verified profitable UTXOs."""
    spent_outpoints = set()
    received_outputs = []
    last_txid = start_after_txid
    active_api = PRIMARY_API

    for page in range(1, max_pages + 1):
        txs = None
        for api in (active_api, FALLBACK_API):
            url = (
                f"{api}/address/{address}/txs"
                if last_txid is None
                else f"{api}/address/{address}/txs/chain/{last_txid}"
            )
            try:
                resp = session.get(url, timeout=20)
                if resp.ok:
                    txs = resp.json()
                    active_api = api
                    break
            except Exception as e:
                print(f"Page {page} error on {api}: {e}")

        if txs is None:
            print(f"Stopping scan at page {page} due to API errors.")
            break
        if not txs:
            print("Reached the end of transaction history.")
            break

        for tx in txs:
            txid = tx["txid"]
            for vin in tx.get("vin", []):
                if "txid" in vin and "vout" in vin:
                    spent_outpoints.add((vin["txid"], vin["vout"]))

            for idx, vout in enumerate(tx.get("vout", [])):
                if (
                    vout.get("scriptpubkey_address") == address
                    and vout["value"] > MIN_INPUT_SATS
                ):
                    received_outputs.append({
                        "txid": txid,
                        "vout": idx,
                        "value": vout["value"],
                    })

        confirmed_txs = [t for t in txs if t.get("status", {}).get("confirmed")]
        if len(confirmed_txs) < 25:
            print(f"Scanned final page {page}.")
            break

        last_txid = confirmed_txs[-1]["txid"]
        if page % 10 == 0 or page == 1:
            print(f"Scanned page {page}/{max_pages} (cursor: {last_txid[:16]}...)")

        time.sleep(0.15)  # Light pacing to avoid 429 rate limits

    candidates = [
        o for o in received_outputs
        if (o["txid"], o["vout"]) not in spent_outpoints
    ]
    print(f"\nFound {len(candidates)} candidate UTXOs (> {MIN_INPUT_SATS} sats). Verifying outspend status...")

    verified = []
    for o in candidates:
        if is_utxo_unspent(active_api, o["txid"], o["vout"]):
            verified.append(o)

    print(f"Resume cursor for next run: START_AFTER_TXID = \"{last_txid}\"")
    return verified


def get_tx_vsize(tx):
    if hasattr(tx, "vsize"):
        return tx.vsize()
    if hasattr(tx, "weight"):
        return (tx.weight() + 3) // 4
    base_tx = Transaction(
        version=tx.version,
        vin=[
            TransactionInput(txid=i.txid, vout=i.vout, script_sig=i.script_sig, sequence=i.sequence)
            for i in tx.vin
        ],
        vout=tx.vout,
        locktime=tx.locktime,
    )
    non_witness_len = len(base_tx.serialize())
    total_len = len(tx.serialize())
    weight = (non_witness_len * 4) + (total_len - non_witness_len)
    return (weight + 3) // 4


def build_and_broadcast_batch(utxo_batch, dest_script, fee_rate):
    vin = []
    total_sats = 0

    for u in utxo_batch:
        tx_in = TransactionInput(
            txid=bytes.fromhex(u["txid"]),
            vout=u["vout"],
            script_sig=Script(b""),
            sequence=0xFFFFFFFD,
            witness=Witness([WITNESS_SCRIPT.data]),  # Raw 0x51 (OP_TRUE)
        )
        vin.append(tx_in)
        total_sats += u["value"]

    tx = Transaction(
        version=2,
        vin=vin,
        vout=[TransactionOutput(value=total_sats, script_pubkey=dest_script)],
        locktime=0,
    )

    vsize = get_tx_vsize(tx)
    fee = int(vsize * fee_rate)
    send_amount = total_sats - fee

    if send_amount <= 330:
        print(f"Skipping batch: total ({total_sats} sats) too low to cover fee ({fee} sats).")
        return

    tx.vout[0].value = send_amount
    raw_tx_hex = tx.serialize().hex()

    print(f"\nBatch Inputs : {len(vin)}")
    print(f"Total Input  : {total_sats} sats")
    print(f"Est. Size    : {vsize} vB")
    print(f"Fee          : {fee} sats ({fee_rate} sat/vB)")
    print(f"Send Amount  : {send_amount} sats")
    print(f"Destination  : {DESTINATION_ADDRESS}")

    for api in (PRIMARY_API, FALLBACK_API):
        bcast = session.post(f"{api}/tx", data=raw_tx_hex, timeout=20)
        if bcast.ok:
            txid = bcast.text.strip()
            print(f"Broadcasted via {api}! TXID: {txid}")
            print(f"Explorer: {EXPLORER_TX_URL}{txid}")
            return
        else:
            print(f"Broadcast to {api} failed ({bcast.status_code}): {bcast.text}")


def main():
    derived_addr = p2wsh(WITNESS_SCRIPT).address(NETWORKS["signet"])
    assert derived_addr == SOURCE_ADDRESS, f"Address mismatch: {derived_addr}"

    dest_script = Script.from_address(DESTINATION_ADDRESS)

    print(f"Scanning up to {MAX_PAGES_TO_SCAN} pages of {SOURCE_ADDRESS}...")
    utxos = fetch_utxos_paginated(
        SOURCE_ADDRESS,
        max_pages=MAX_PAGES_TO_SCAN,
        start_after_txid=START_AFTER_TXID,
    )

    if not utxos:
        print("No unspent profitable outputs found in this range.")
        return

    utxos.sort(key=lambda x: x["value"], reverse=True)
    print(f"Verified profitable UTXOs: {len(utxos)}")

    for i in range(0, len(utxos), MAX_INPUTS_PER_TX):
        batch = utxos[i : i + MAX_INPUTS_PER_TX]
        build_and_broadcast_batch(batch, dest_script, FEE_RATE_SAT_VB)


if __name__ == "__main__":
    main()
