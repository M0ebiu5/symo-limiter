#!/usr/bin/env python3
"""Set Fronius Symo 5K active-power limit (% of WMax) via Modbus TCP.

Uses SunSpec Model 123 (Immediate Inverter Controls). The model's base
address differs between firmware/register-map variants (int+SF vs float),
so we walk the SunSpec model chain to locate it instead of hardcoding.

Requires: pip install 'pymodbus>=3.0'

Usage:
    python3 set_power_limit_zero.py 0          # throttle to 0%
    python3 set_power_limit_zero.py 50         # throttle to 50%
    python3 set_power_limit_zero.py 100        # full output (limit still enabled)
    python3 set_power_limit_zero.py --disable  # turn the limit off entirely
"""

import argparse

from pymodbus.client import ModbusTcpClient

HOST = "192.168.4.170"
PORT = 502
UNIT = 1

SUNSPEC_BASE = 40000  # Fronius places the 'SunS' marker here.
SUNS_MARKER = [0x5375, 0x6E53]  # 'Su', 'nS' as big-endian uint16 pair.
MODEL_IMMEDIATE_CONTROLS = 123
END_MARKER = 0xFFFF

# Offsets within Model 123, relative to the model header (ID register).
OFF_WMAX_LIM_PCT      = 5   # uint16, scaled by WMaxLimPct_SF
OFF_WMAX_LIM_PCT_RVRT = 7   # uint16 seconds; 0 = persistent
OFF_WMAX_LIM_ENA      = 9   # enum16: 0=disabled, 1=enabled
OFF_WMAX_LIM_PCT_SF   = 23  # sunssf (int16)


def _check(rr, what):
    if rr.isError():
        raise SystemExit(f"{what} failed: {rr}")
    return rr


def _to_int16(u):
    return u - 0x10000 if u >= 0x8000 else u


def find_model_base(client, target_id):
    """Return the address of the model header (ID register) for target_id."""
    rr = _check(
        client.read_holding_registers(address=SUNSPEC_BASE, count=2, slave=UNIT),
        f"read SunS marker @ {SUNSPEC_BASE}",
    )
    if rr.registers != SUNS_MARKER:
        raise SystemExit(
            f"SunSpec marker not found at {SUNSPEC_BASE}: got {rr.registers}"
        )

    addr = SUNSPEC_BASE + 2  # first model header follows the marker
    while True:
        hdr = _check(
            client.read_holding_registers(address=addr, count=2, slave=UNIT),
            f"read model header @ {addr}",
        )
        model_id, length = hdr.registers
        if model_id == END_MARKER:
            raise SystemExit(f"SunSpec model {target_id} not present on device")
        if model_id == target_id:
            return addr
        addr += 2 + length  # skip header + body


def main():
    ap = argparse.ArgumentParser(
        description="Set Fronius Symo active-power limit via Modbus TCP."
    )
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument(
        "percent",
        type=float,
        nargs="?",
        help="Power limit as percent of WMax (0-100).",
    )
    g.add_argument(
        "--disable",
        action="store_true",
        help="Disable the power limit (WMaxLim_Ena=0).",
    )
    args = ap.parse_args()

    if not args.disable and not 0.0 <= args.percent <= 100.0:
        raise SystemExit("percent must be between 0 and 100")

    client = ModbusTcpClient(HOST, port=PORT)
    if not client.connect():
        raise SystemExit(f"Could not connect to {HOST}:{PORT}")
    try:
        base = find_model_base(client, MODEL_IMMEDIATE_CONTROLS)

        if args.disable:
            _check(
                client.write_register(
                    address=base + OFF_WMAX_LIM_ENA, value=0, slave=UNIT
                ),
                "write WMaxLim_Ena=0",
            )
            print("Power limit disabled.")
            return

        sf_rr = _check(
            client.read_holding_registers(
                address=base + OFF_WMAX_LIM_PCT_SF, count=1, slave=UNIT
            ),
            "read WMaxLimPct_SF",
        )
        sf = _to_int16(sf_rr.registers[0])
        raw = round(args.percent * (10 ** -sf))
        if not 0 <= raw <= 0xFFFF:
            raise SystemExit(
                f"encoded value {raw} out of uint16 range (percent={args.percent}, SF={sf})"
            )

        writes = [
            ("WMaxLimPct",         base + OFF_WMAX_LIM_PCT,      raw),
            ("WMaxLimPct_RvrtTms", base + OFF_WMAX_LIM_PCT_RVRT, 0),
            ("WMaxLim_Ena",        base + OFF_WMAX_LIM_ENA,      1),
        ]
        for name, addr, value in writes:
            _check(
                client.write_register(address=addr, value=value, slave=UNIT),
                f"write {name}={value} @ {addr}",
            )
            print(f"  {name:20s} @ {addr} = {value}")

        print(f"Power limit set to {args.percent}% (raw={raw}, SF={sf}) and enabled.")
    finally:
        client.close()


if __name__ == "__main__":
    main()
