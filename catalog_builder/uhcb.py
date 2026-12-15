"""Binary-compatible UHCB v1 reader and writer matching ``smarthome-core::catalog-engine``."""

from __future__ import annotations

import bisect
import json
import struct
import zlib
from typing import Any

UHCB_MAGIC = b"UHCB"
UHCB_VERSION = 1
_HEADER_FMT = struct.Struct("<4sII")  # magic, version, count
_ENTRY_FMT = struct.Struct("<IIII")  # key_off, key_len, val_off, val_len


def _deflate_raw(data: bytes) -> bytes:
    comp = zlib.compressobj(level=9, wbits=-zlib.MAX_WBITS)
    return comp.compress(data) + comp.flush()


def _inflate_raw(data: bytes) -> bytes:
    return zlib.decompress(data, wbits=-zlib.MAX_WBITS)


class CatalogBuilder:
    """Sorted, raw-deflate UHCB v1 binary archive builder."""

    def __init__(self) -> None:
        self._entries: dict[bytes, bytes] = {}

    def insert_bytes(self, key: str, value: bytes) -> None:
        self._entries[key.encode("utf-8")] = value

    def insert_json(self, key: str, value: Any) -> None:
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._entries[key.encode("utf-8")] = raw

    def build_bytes(self) -> bytes:
        items = sorted(self._entries.items(), key=lambda kv: kv[0])
        count = len(items)
        keys_base = _HEADER_FMT.size + count * _ENTRY_FMT.size

        keys_blob = bytearray()
        vals_blob = bytearray()
        records: list[tuple[int, int, int, int]] = []

        for k_bytes, raw_val in items:
            k_off = len(keys_blob)
            k_len = len(k_bytes)
            keys_blob.extend(k_bytes)

            comp = _deflate_raw(raw_val)
            v_off = len(vals_blob)
            v_len = len(comp)
            vals_blob.extend(comp)

            records.append((k_off, k_len, v_off, v_len))

        vals_base = keys_base + len(keys_blob)
        out = bytearray()
        out.extend(_HEADER_FMT.pack(UHCB_MAGIC, UHCB_VERSION, count))
        for k_off, k_len, v_off, v_len in records:
            out.extend(_ENTRY_FMT.pack(keys_base + k_off, k_len, vals_base + v_off, v_len))
        out.extend(keys_blob)
        out.extend(vals_blob)
        return bytes(out)


class CatalogArchiveReader:
    """Zero-copy memoryview-backed UHCB v1 binary search reader."""

    def __init__(self, raw: bytes) -> None:
        if len(raw) < _HEADER_FMT.size:
            raise ValueError("UHCB buffer too small")
        magic, ver, count = _HEADER_FMT.unpack_from(raw, 0)
        if magic != UHCB_MAGIC or ver != UHCB_VERSION:
            raise ValueError(f"Invalid UHCB header: {magic!r} v{ver}")
        min_len = _HEADER_FMT.size + count * _ENTRY_FMT.size
        if len(raw) < min_len:
            raise ValueError("Truncated UHCB index table")
        self._mv = memoryview(raw)
        self._count = count

    def __len__(self) -> int:
        return self._count

    def _entry_key(self, idx: int) -> bytes:
        off = _HEADER_FMT.size + idx * _ENTRY_FMT.size
        k_off, k_len, _, _ = _ENTRY_FMT.unpack_from(self._mv, off)
        return bytes(self._mv[k_off : k_off + k_len])

    def get_bytes(self, key: str) -> bytes | None:
        needle = key.encode("utf-8")
        lo, hi = 0, self._count
        while lo < hi:
            mid = (lo + hi) // 2
            off = _HEADER_FMT.size + mid * _ENTRY_FMT.size
            k_off, k_len, v_off, v_len = _ENTRY_FMT.unpack_from(self._mv, off)
            mid_k = bytes(self._mv[k_off : k_off + k_len])
            if mid_k < needle:
                lo = mid + 1
            elif mid_k > needle:
                hi = mid
            else:
                return _inflate_raw(bytes(self._mv[v_off : v_off + v_len]))
        return None

    def get_json(self, key: str) -> Any:
        raw = self.get_bytes(key)
        return json.loads(raw) if raw is not None else None
