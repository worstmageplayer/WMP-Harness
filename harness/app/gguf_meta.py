import struct
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO, Callable

_SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
_STRING, _ARRAY = 8, 9
_MAX_ITEMS = 10_000_000
_MAX_KEYS = 100_000
_KEPT_ITEMS = 4096
_CACHE_BYTES_PER_VALUE = 34 / 32
_EXTRA_BYTES_PER_TOKEN = 2048


def _read(fh: BinaryIO, fmt: str) -> Any:
    raw = fh.read(struct.calcsize(fmt))
    return struct.unpack(fmt, raw)[0]


def _size(fh: BinaryIO, limit: int) -> int:
    value = _read(fh, "<Q")
    if value > limit:
        raise ValueError("not a readable GGUF header")
    return value


def _value(fh: BinaryIO, kind: int) -> Any:
    if kind == _STRING:
        return fh.read(_size(fh, 1 << 28)).decode("utf-8", errors="replace")
    if kind != _ARRAY:
        return _read(fh, _SCALARS[kind])
    item_kind = _read(fh, "<I")
    count = _size(fh, _MAX_ITEMS)
    if item_kind == _STRING:
        for _ in range(count):
            fh.seek(_size(fh, 1 << 28), 1)
        return None
    if item_kind == _ARRAY:
        for _ in range(count):
            _value(fh, _ARRAY)
        return None
    width = struct.calcsize(_SCALARS[item_kind])
    if count > _KEPT_ITEMS:
        fh.seek(count * width, 1)
        return None
    return [_read(fh, _SCALARS[item_kind]) for _ in range(count)]


@lru_cache(maxsize=64)
def _load(path: str, mtime_ns: int, size: int) -> dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            if fh.read(4) != b"GGUF" or _read(fh, "<I") < 2:
                return {}
            _read(fh, "<Q")
            meta: dict[str, Any] = {}
            for _ in range(_size(fh, _MAX_KEYS)):
                key = _value(fh, _STRING)
                meta[key] = _value(fh, _read(fh, "<I"))
            return meta
    except (OSError, ValueError, KeyError, struct.error):
        return {}


def read_metadata(path: Path) -> dict[str, Any]:
    try:
        st = path.stat()
    except OSError:
        return {}
    return _load(str(path), st.st_mtime_ns, st.st_size)


def _per_layer(value: Any, layers: int) -> list[int]:
    if isinstance(value, list):
        return [int(v) for v in value][:layers]
    return [int(value or 0)] * layers


def _growing_layers(get: Callable[[str], Any], layers: int) -> list[bool] | None:
    recurrent, interval = get("attention.recurrent_layers"), get("full_attention_interval")
    window, pattern = get("attention.sliding_window"), get("attention.sliding_window_pattern")
    if isinstance(recurrent, list):
        return [not flag for flag in recurrent][:layers]
    if get("ssm.group_count") and not interval:
        interval = 4
    if isinstance(interval, int) and interval > 0:
        trunk = layers - int(get("nextn_predict_layers") or 0)
        return [i >= trunk or (i + 1) % interval == 0 for i in range(layers)]
    if get("ssm.state_size") and not isinstance(get("attention.head_count_kv"), list):
        return None
    if window:
        if isinstance(pattern, list):
            return [not flag for flag in pattern][:layers]
        if isinstance(pattern, int) and pattern > 1:
            return [(i + 1) % pattern == 0 for i in range(layers)]
        return None
    return [True] * layers


def context_limits(meta: dict[str, Any]) -> tuple[int | None, float | None]:
    arch = meta.get("general.architecture")

    def get(name: str) -> Any:
        return meta.get(f"{arch}.{name}")

    longest = get("context_length")
    longest = int(longest) if isinstance(longest, int) and longest > 0 else None
    layers, heads = get("block_count"), get("attention.head_count")
    if not isinstance(layers, int) or not heads or get("attention.key_length_mla"):
        return longest, None
    head_list = _per_layer(heads, layers)
    kv_heads = _per_layer(get("attention.head_count_kv") or heads, layers)
    width = (get("embedding_length") or 0) // max(1, *head_list)
    per_head = (get("attention.key_length") or width) + (get("attention.value_length") or width)
    growing = _growing_layers(get, layers)
    if growing is None:
        return longest, None
    values = sum(n * per_head + 2 * (get("attention.indexer.key_length") or 0) for n, grows in zip(kv_heads, growing) if grows)
    if values <= 0:
        return longest, None
    return longest, values * _CACHE_BYTES_PER_VALUE + _EXTRA_BYTES_PER_TOKEN
