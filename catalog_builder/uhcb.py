"""Binary-compatible UHCB v1 & v2 reader and writer matching ``smarthome-core::catalog-engine``."""

from __future__ import annotations

import json
import struct
import zlib
from typing import Any

UHCB_MAGIC = b"UHCB"
UHCB_VERSION_V1 = 1
UHCB_VERSION_V2 = 2
UHCB_VERSION = UHCB_VERSION_V2

_V1_HEADER_FMT = struct.Struct("<4sII")  # magic, version, count
_V2_HEADER_FMT = struct.Struct("<4sIIII")  # magic, version, count, num_blocks, flags
_ENTRY_FMT = struct.Struct("<IIII")  # v1: k_off, k_len, v_off, v_len; v2: fk_off, fk_len, c_off, c_len_flags
_U32_FMT = struct.Struct("<I")
_U16_FMT = struct.Struct("<H")

V2_BLOCK_SIZE = 64
V2_BUCKET_COUNT = 257
V2_DIR_OFFSET = _V2_HEADER_FMT.size + V2_BUCKET_COUNT * 4  # 20 + 1028 = 1048
V2_RAW_BLOCK_FLAG = 0x8000_0000


def _deflate_raw(data: bytes) -> bytes:
    comp = zlib.compressobj(level=9, wbits=-zlib.MAX_WBITS)
    return comp.compress(data) + comp.flush()


def _inflate_raw(data: bytes) -> bytes:
    return zlib.decompress(data, wbits=-zlib.MAX_WBITS)


def _enc_uvarint(n: int, out: bytearray) -> None:
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)


def _dec_uvarint(buf: bytes | memoryview, pos: int) -> tuple[int, int]:
    val = 0
    shift = 0
    buf_len = len(buf)
    while True:
        if pos >= buf_len or shift > 63:
            raise ValueError("Corrupt uvarint in UHCB v2 block")
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return val, pos
        shift += 7


class CatalogBuilder:
    """Sorted, raw-deflate UHCB v2 (default) and v1 binary archive builder."""

    def __init__(self) -> None:
        self._entries: dict[bytes, bytes] = {}

    def insert_bytes(self, key: str, value: bytes) -> None:
        self._entries[key.encode("utf-8")] = value

    def insert_json(self, key: str, value: Any) -> None:
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._entries[key.encode("utf-8")] = raw

    def build_bytes(self) -> bytes:
        """Build UHCB v2 (Block-64 front-coded raw-deflate blocks + 257-entry 1st-byte index)."""
        items = sorted(self._entries.items(), key=lambda kv: kv[0])
        count = len(items)
        num_blocks = (count + V2_BLOCK_SIZE - 1) // V2_BLOCK_SIZE if count else 0
        fkeys_base = V2_DIR_OFFSET + num_blocks * _ENTRY_FMT.size

        fkeys_blob = bytearray()
        blocks_blob = bytearray()
        first_keys: list[bytes] = []
        dir_records: list[tuple[int, int, int, int]] = []

        for start in range(0, count, V2_BLOCK_SIZE):
            chunk = items[start : start + V2_BLOCK_SIZE]
            raw_blk = bytearray()
            raw_blk.extend(_U16_FMT.pack(len(chunk)))

            fk = chunk[0][0]
            first_keys.append(fk)
            fk_off = len(fkeys_blob)
            fk_len = len(fk)
            fkeys_blob.extend(fk)

            prev_k = b""
            for k_bytes, val_bytes in chunk:
                max_pref = min(len(prev_k), len(k_bytes))
                cpl = 0
                while cpl < max_pref and prev_k[cpl] == k_bytes[cpl]:
                    cpl += 1
                suf = k_bytes[cpl:]
                _enc_uvarint(cpl, raw_blk)
                _enc_uvarint(len(suf), raw_blk)
                _enc_uvarint(len(val_bytes), raw_blk)
                raw_blk.extend(suf)
                raw_blk.extend(val_bytes)
                prev_k = k_bytes

            raw_bytes = bytes(raw_blk)
            compressed = _deflate_raw(raw_bytes)
            c_off = len(blocks_blob)
            if len(compressed) < len(raw_bytes):
                blocks_blob.extend(compressed)
                len_flags = len(compressed)
            else:
                blocks_blob.extend(raw_bytes)
                len_flags = len(raw_bytes) | V2_RAW_BLOCK_FLAG
            dir_records.append((fk_off, fk_len, c_off, len_flags))

        buckets = [num_blocks] * V2_BUCKET_COUNT
        for b in range(256):
            pos = num_blocks
            for blk_idx, fk in enumerate(first_keys):
                if fk and fk[0] >= b:
                    pos = blk_idx
                    break
            buckets[b] = pos
        buckets[256] = num_blocks

        blocks_base = fkeys_base + len(fkeys_blob)
        out = bytearray()
        out.extend(_V2_HEADER_FMT.pack(UHCB_MAGIC, UHCB_VERSION_V2, count, num_blocks, 0))
        for b_idx in buckets:
            out.extend(_U32_FMT.pack(b_idx))
        for fk_off, fk_len, c_off, len_flags in dir_records:
            out.extend(_ENTRY_FMT.pack(fkeys_base + fk_off, fk_len, blocks_base + c_off, len_flags))
        out.extend(fkeys_blob)
        out.extend(blocks_blob)
        return bytes(out)

    def build_v1_bytes(self) -> bytes:
        """Build legacy UHCB v1 archive (retained for format compatibility tests)."""
        items = sorted(self._entries.items(), key=lambda kv: kv[0])
        count = len(items)
        keys_base = _V1_HEADER_FMT.size + count * _ENTRY_FMT.size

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
        out.extend(_V1_HEADER_FMT.pack(UHCB_MAGIC, UHCB_VERSION_V1, count))
        for k_off, k_len, v_off, v_len in records:
            out.extend(_ENTRY_FMT.pack(keys_base + k_off, k_len, vals_base + v_off, v_len))
        out.extend(keys_blob)
        out.extend(vals_blob)
        return bytes(out)


class CatalogArchiveReader:
    """Zero-copy memoryview-backed UHCB v1 & v2 binary search reader."""

    def __init__(self, raw: bytes) -> None:
        if len(raw) < _V1_HEADER_FMT.size:
            raise ValueError("UHCB buffer too small")
        magic, ver, count = _V1_HEADER_FMT.unpack_from(raw, 0)
        if magic != UHCB_MAGIC:
            raise ValueError(f"Invalid UHCB magic: {magic!r}")
        if ver == UHCB_VERSION_V1:
            min_len = _V1_HEADER_FMT.size + count * _ENTRY_FMT.size
            if len(raw) < min_len:
                raise ValueError("Truncated UHCB v1 index table")
            num_blocks = 0
        elif ver == UHCB_VERSION_V2:
            if len(raw) < V2_DIR_OFFSET:
                raise ValueError("Truncated UHCB v2 header/buckets")
            _, _, count, num_blocks, _ = _V2_HEADER_FMT.unpack_from(raw, 0)
            min_len = V2_DIR_OFFSET + num_blocks * _ENTRY_FMT.size
            if len(raw) < min_len:
                raise ValueError("Truncated UHCB v2 block directory")
        else:
            raise ValueError(f"Unsupported UHCB version: {ver}")
        self._mv = memoryview(raw)
        self._version = ver
        self._count = count
        self._num_blocks = num_blocks

    @property
    def version(self) -> int:
        return self._version

    @property
    def num_blocks(self) -> int:
        return self._num_blocks

    def __len__(self) -> int:
        return self._count

    def _v2_bucket(self, idx: int) -> int:
        off = _V2_HEADER_FMT.size + idx * 4
        return _U32_FMT.unpack_from(self._mv, off)[0]

    def _v2_dir_entry(self, blk: int) -> tuple[bytes, memoryview, bool] | None:
        if blk < 0 or blk >= self._num_blocks:
            return None
        off = V2_DIR_OFFSET + blk * _ENTRY_FMT.size
        fk_off, fk_len, c_off, c_len_flags = _ENTRY_FMT.unpack_from(self._mv, off)
        is_raw = (c_len_flags & V2_RAW_BLOCK_FLAG) != 0
        c_len = c_len_flags & ~V2_RAW_BLOCK_FLAG
        if fk_off + fk_len > len(self._mv) or c_off + c_len > len(self._mv):
            return None
        return (
            bytes(self._mv[fk_off : fk_off + fk_len]),
            self._mv[c_off : c_off + c_len],
            is_raw,
        )

    def _v2_candidate_block(self, needle: bytes) -> int | None:
        if self._num_blocks == 0:
            return None
        if not needle:
            lo_init, hi_init = 0, self._num_blocks
        else:
            fb = needle[0]
            lo_init = max(0, self._v2_bucket(fb) - 1)
            hi_init = min(self._v2_bucket(fb + 1), self._num_blocks)
        if lo_init >= hi_init:
            return None
        lo, hi = lo_init, hi_init
        while lo < hi:
            mid = (lo + hi) // 2
            entry = self._v2_dir_entry(mid)
            if entry is None:
                return None
            if entry[0] <= needle:
                lo = mid + 1
            else:
                hi = mid
        if lo == lo_init:
            return None
        return lo - 1

    def _v2_scan_block(self, blk: int, needle: bytes) -> bytes | None:
        entry = self._v2_dir_entry(blk)
        if entry is None:
            raise ValueError(f"UHCB v2 block index {blk} out of bounds")
        _, comp, is_raw = entry
        raw_blk = bytes(comp) if is_raw else _inflate_raw(bytes(comp))
        if len(raw_blk) < 2:
            raise ValueError("Truncated UHCB v2 block header")
        entry_count = _U16_FMT.unpack_from(raw_blk, 0)[0]
        pos = 2
        cur_key = bytearray()
        mv_blk = memoryview(raw_blk)
        blk_len = len(raw_blk)
        for _ in range(entry_count):
            cpl, pos = _dec_uvarint(mv_blk, pos)
            suf_len, pos = _dec_uvarint(mv_blk, pos)
            val_len, pos = _dec_uvarint(mv_blk, pos)
            if pos + suf_len + val_len > blk_len or cpl > len(cur_key):
                raise ValueError("Corrupt UHCB v2 block record")
            del cur_key[cpl:]
            cur_key.extend(mv_blk[pos : pos + suf_len])
            pos += suf_len
            val_start = pos
            pos += val_len
            cur_bytes = bytes(cur_key)
            if cur_bytes == needle:
                return raw_blk[val_start:pos]
            if cur_bytes > needle:
                return None
        return None

    def get_raw_bytes(self, key: str) -> bytes | None:
        """Exact key lookup without fallback derivation."""
        needle = key.encode("utf-8")
        if self._version == UHCB_VERSION_V1:
            lo, hi = 0, self._count
            while lo < hi:
                mid = (lo + hi) // 2
                off = _V1_HEADER_FMT.size + mid * _ENTRY_FMT.size
                k_off, k_len, v_off, v_len = _ENTRY_FMT.unpack_from(self._mv, off)
                mid_k = bytes(self._mv[k_off : k_off + k_len])
                if mid_k < needle:
                    lo = mid + 1
                elif mid_k > needle:
                    hi = mid
                else:
                    return _inflate_raw(bytes(self._mv[v_off : v_off + v_len]))
            return None

        blk = self._v2_candidate_block(needle)
        if blk is None:
            return None
        return self._v2_scan_block(blk, needle)

    def contains_raw_key(self, key: str) -> bool:
        return self.get_raw_bytes(key) is not None

    def get_bytes(self, key: str) -> bytes | None:
        raw = self.get_raw_bytes(key)
        if raw is not None:
            return raw
        # Compatibility fallback when redundant urn:<model> / pname:<model> keys are omitted in v2 archives.
        if key.startswith("urn:"):
            model_raw = self.get_raw_bytes(f"model:{key[4:]}")
            if model_raw is not None:
                doc = json.loads(model_raw)
                if "urn" in doc:
                    return json.dumps(doc["urn"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        elif key.startswith("pname:"):
            model_raw = self.get_raw_bytes(f"model:{key[6:]}")
            if model_raw is not None:
                doc = json.loads(model_raw)
                pname = {k: doc[k] for k in ("zh", "en") if k in doc}
                if pname:
                    return json.dumps(pname, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return None

    def get_json(self, key: str) -> Any:
        raw = self.get_bytes(key)
        return json.loads(raw) if raw is not None else None
