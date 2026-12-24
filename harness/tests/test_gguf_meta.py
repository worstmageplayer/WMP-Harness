import struct
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app.gguf_meta import context_limits, read_metadata


def _string(text: str) -> bytes:
    raw = text.encode()
    return struct.pack("<Q", len(raw)) + raw


def _pack(value) -> bytes:
    if isinstance(value, str):
        return struct.pack("<I", 8) + _string(value)
    if isinstance(value, bool):
        return struct.pack("<I?", 7, value)
    if isinstance(value, int):
        return struct.pack("<II", 4, value)
    if isinstance(value, float):
        return struct.pack("<If", 6, value)
    head = struct.pack("<I", 9)
    if isinstance(value[0], str):
        return head + struct.pack("<IQ", 8, len(value)) + b"".join(map(_string, value))
    if isinstance(value[0], bool):
        return head + struct.pack(f"<IQ{len(value)}?", 7, len(value), *value)
    return head + struct.pack(f"<IQ{len(value)}I", 4, len(value), *value)


def gguf_bytes(meta: dict) -> bytes:
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(meta)) + b"".join(_string(k) + _pack(v) for k, v in meta.items())


def _model(**extra) -> dict:
    return {
        "general.architecture": "x",
        "tokenizer.ggml.tokens": ["a", "bc"] * 50,
        "x.context_length": 1048576,
        "x.block_count": 4,
        "x.embedding_length": 64,
        "x.attention.head_count": 8,
        "x.attention.head_count_kv": 2,
        "x.attention.key_length": 16,
        "x.attention.value_length": 16,
        "x.rope.freq_base": 10000.0,
        **{f"x.{k}": v for k, v in extra.items()},
    }


def _bytes(values: int) -> float:
    return values * 34 / 32 + 2048


class GgufMetaTests(unittest.TestCase):
    def _read(self, raw: bytes) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.gguf"
            path.write_bytes(raw)
            return read_metadata(path)

    def test_reads_the_header_of_a_model_file(self) -> None:
        meta = self._read(gguf_bytes(_model()))
        self.assertEqual(meta["x.context_length"], 1048576)
        self.assertEqual(context_limits(meta), (1048576, _bytes(4 * 2 * 32)))

    def test_unreadable_files_give_nothing(self) -> None:
        good = gguf_bytes(_model())
        for raw in (b"", b"GGUF", b"not a model", good[:60], good[:4] + b"\xff" * 40):
            with self.subTest(raw=raw[:12]):
                self.assertEqual(self._read(raw), {})
        self.assertEqual(read_metadata(Path("/does/not/exist.gguf")), {})
        self.assertEqual(context_limits({}), (None, None))

    def test_only_layers_that_grow_with_context_count(self) -> None:
        cases = {
            "interval": ({"full_attention_interval": 4}, _bytes(1 * 2 * 32)),
            "qwen hybrid": ({"ssm.group_count": 16, "ssm.state_size": 128, "nextn_predict_layers": 1}, _bytes(1 * 2 * 32)),
            "extra index cache": ({"full_attention_interval": 2, "attention.indexer.key_length": 8}, _bytes(2 * (2 * 32 + 16))),
            "recurrent": ({"attention.recurrent_layers": [True, True, False, False]}, _bytes(2 * 2 * 32)),
            "per layer heads": ({"attention.head_count_kv": [0, 2, 0, 0], "ssm.state_size": 16}, _bytes(2 * 32)),
            "window every other": ({"attention.sliding_window": 512, "attention.sliding_window_pattern": 2}, _bytes(2 * 2 * 32)),
            "window unknown": ({"attention.sliding_window": 512}, None),
            "recurrent unknown": ({"ssm.state_size": 16}, None),
            "compressed attention": ({"attention.key_length_mla": 16}, None),
        }
        for name, (extra, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(context_limits(_model(**extra)), (1048576, expected))


if __name__ == "__main__":
    unittest.main()
