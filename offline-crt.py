#!/usr/bin/env python3
import sys
import json
from decimal import Decimal
from embit import script
from embit.transaction import Transaction, TransactionInput, TransactionOutput


def build_op_return_script(hex_data):
    data = bytes.fromhex(hex_data)
    if len(data) == 0:
        push = b""
    elif len(data) <= 75:
        push = bytes([len(data)]) + data
    elif len(data) <= 255:
        push = b"\x4c" + bytes([len(data)]) + data
    else:
        push = b"\x4d" + len(data).to_bytes(2, "little") + data
    return script.Script(b"\x6a" + push)


def main():
    # Read all lines from stdin just like bitcoin-cli -stdin
    lines = [line.strip() for line in sys.stdin if line.strip()]

    if len(lines) < 2:
        sys.stderr.write("Error: Expected at least 2 JSON lines (inputs and outputs)\n")
        sys.exit(1)

    inputs_json = json.loads(lines[0])
    outputs_json = json.loads(lines[1])
    locktime = int(json.loads(lines[2])) if len(lines) > 2 else 0
    replaceable = bool(json.loads(lines[3])) if len(lines) > 3 else False

    # 1. Build Inputs
    txins = []
    for inp in inputs_json:
        txid_bytes = bytes.fromhex(inp["txid"])
        vout = int(inp["vout"])

        # Determine sequence number (RBF vs Locktime vs Final)
        if "sequence" in inp:
            seq = int(inp["sequence"])
        elif replaceable:
            seq = 0xfffffffd  # BIP125 RBF signaling
        elif locktime > 0:
            seq = 0xfffffffe  # Enable locktime
        else:
            seq = 0xffffffff  # Final

        ssig = script.Script(bytes.fromhex(inp["scriptSig"])) if "scriptSig" in inp else script.Script(b"")
        txins.append(TransactionInput(txid_bytes, vout, script_sig=ssig, sequence=seq))

    # 2. Build Outputs
    # bitcoin-cli accepts either a single dict {"addr": amount} or a list of dicts [{"addr": amount}, {"data": "hex"}]
    if isinstance(outputs_json, dict):
        outputs_list = [{k: v} for k, v in outputs_json.items()]
    else:
        outputs_list = outputs_json

    txouts = []
    for out_obj in outputs_list:
        for key, val in out_obj.items():
            if key == "data":
                # OP_RETURN data output with proper pushdata opcode
                spk = build_op_return_script(val)
                txouts.append(TransactionOutput(0, spk))
            else:
                # Standard address output (convert BTC float/string to satoshis safely)
                sats = int((Decimal(str(val)) * Decimal("100000000")).to_integral_value())
                spk = script.address_to_scriptpubkey(key)
                txouts.append(TransactionOutput(sats, spk))

    # 3. Serialize and print raw hex
    tx = Transaction(version=2, vin=txins, vout=txouts, locktime=locktime)
    print(tx.serialize().hex())


if __name__ == "__main__":
    main()
