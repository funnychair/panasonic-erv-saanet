#!/usr/bin/env python3
"""Decode a logic-analyzer capture of the ERV module port (UART 8N1).

Input: CSV exported from PulseView/sigrok with a time column and one or two
digital channel columns, e.g.

    Time[s], Channel 0, Channel 1
    0.000000, 1, 1
    0.000104, 0, 1
    ...

Usage:
    python3 tools/sniff_decode.py capture.csv                 # auto baud
    python3 tools/sniff_decode.py capture.csv --baud 9600
    python3 tools/sniff_decode.py capture.csv --channels 1,2

Output: per-channel byte stream split into frames at idle gaps, with the
inter-frame gap in milliseconds.  It also reports candidate checksums
(XOR / sum) for each frame so a protocol can be guessed from a few captures.
"""
from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass

STANDARD_BAUDS = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)


@dataclass
class Edge:
    t: float
    level: int


def load_capture(path: str) -> tuple[list[str], list[list[float]]]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.reader(handle))
    if not rows:
        raise SystemExit("empty capture")
    header = [h.strip() for h in rows[0]]
    data = []
    for row in rows[1:]:
        if len(row) < 2 or not row[0].strip():
            continue
        try:
            data.append([float(cell) for cell in row[:len(header)]])
        except ValueError:
            continue
    if not data:
        raise SystemExit("no numeric rows")
    return header, data


def channel_edges(times: list[float], levels: list[int]) -> list[Edge]:
    edges = [Edge(times[0], levels[0])]
    for t, level in zip(times[1:], levels[1:]):
        if level != edges[-1].level:
            edges.append(Edge(t, level))
    return edges


def autobaud(edges: list[Edge]) -> float:
    """Smallest pulse width is one bit; snap to the nearest standard baud."""
    widths = [b.t - a.t for a, b in zip(edges, edges[1:]) if b.t - a.t > 1e-7]
    if not widths:
        return 9600.0
    bit = min(widths)
    raw = 1.0 / bit
    return float(min(STANDARD_BAUDS, key=lambda b: abs(b - raw)))


def decode_channel(edges: list[Edge], baud: float, idle_bits: float = 4.0) -> list[tuple[float, bytes, float]]:
    """Return frames as (start_time, payload, gap_after_ms)."""
    bit = 1.0 / baud
    frames: list[tuple[float, bytes, float]] = []
    current = bytearray()
    frame_start = None
    last_byte_end = None
    i = 0
    while i < len(edges):
        edge = edges[i]
        # start bit = falling edge while idle high
        if edge.level != 0:
            i += 1
            continue
        start = edge.t
        # if too long since previous byte, close the frame
        if last_byte_end is not None and start - last_byte_end > idle_bits * bit:
            if current:
                frames.append((frame_start if frame_start is not None else start,
                               bytes(current), (start - last_byte_end) * 1000))
            current = bytearray()
        if not current:
            frame_start = start
        value = 0
        ok = True
        for b in range(8):
            sample_t = start + (1.5 + b) * bit
            # find level at sample_t
            j = i
            level = edges[j].level
            while j + 1 < len(edges) and edges[j + 1].t <= sample_t:
                j += 1
                level = edges[j].level
            if level:
                value |= 1 << b
        stop_t = start + 9.5 * bit
        j = i
        level = edges[j].level
        while j + 1 < len(edges) and edges[j + 1].t <= stop_t:
            j += 1
            level = edges[j].level
        if not level:
            ok = False
        if ok:
            current.append(value)
            last_byte_end = start + 10 * bit
        # advance past this byte
        while i < len(edges) and edges[i].t < start + 10 * bit:
            i += 1
        if i == 0:
            i = 1
    if current:
        frames.append((frame_start if frame_start is not None else 0.0, bytes(current), 0.0))
    return frames


def checksum_candidates(payload: bytes) -> str:
    body = payload[:-1]
    xor_all = 0
    for byte in body:
        xor_all ^= byte
    return f"xor=0x{xor_all:02X} sum=0x{sum(body) & 0xFF:02X} last=0x{payload[-1]:02X}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("capture")
    parser.add_argument("--baud", type=float, default=None)
    parser.add_argument("--channels", default="", help="comma separated column indexes (1-based, default: all except time)")
    parser.add_argument("--idle-bits", type=float, default=4.0)
    args = parser.parse_args()

    header, data = load_capture(args.capture)
    times = [row[0] for row in data]
    if args.channels:
        cols = [int(x) - 1 for x in args.channels.split(",")]
    else:
        cols = list(range(1, len(header)))

    for col in cols:
        if col >= len(header):
            continue
        levels = [1 if row[col] else 0 for row in data]
        edges = channel_edges(times, levels)
        baud = args.baud or autobaud(edges)
        frames = decode_channel(edges, baud, args.idle_bits)
        print(f"== {header[col]}  baud={baud:.0f}  frames={len(frames)} ==")
        for start, payload, gap in frames:
            hexs = " ".join(f"{b:02X}" for b in payload)
            print(f"  t={start:8.4f}s  gap_after={gap:6.2f}ms  {hexs}   [{checksum_candidates(payload)}]")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
