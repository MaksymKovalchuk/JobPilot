"""One isolated CPU inference process per batch. No service or runtime downloads."""

import hashlib
import json
import sys
from pathlib import Path

MODEL_SHA256 = "66fc00f5f29afcaff34092e1bdd20008ca3918265a82fb9695a551e510cc4ebc"
VOCAB_SHA256 = "b60b6b43406a48bf3638526314f3d232d97058bc93472ff2de930d43686fa441"
FILES = {"model.onnx": MODEL_SHA256, "tokenizer.json": VOCAB_SHA256}


def verify(path):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != FILES[path.name]:
            raise ValueError("Unexpected encoder file")


def main():
    import numpy as np
    import onnxruntime as rt
    from tokenizers import Tokenizer

    root = Path(sys.prefix)
    for name in FILES:
        verify(root / name)
    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
    cfg = rt.SessionOptions()
    cfg.intra_op_num_threads = 2
    cfg.inter_op_num_threads = 1
    session = rt.InferenceSession(str(root / "model.onnx"), cfg, providers=["CPUExecutionProvider"])
    texts = json.load(sys.stdin)
    vectors = []
    for start in range(0, len(texts), 8):
        items = tokenizer.encode_batch(texts[start : start + 8])
        ids = np.asarray([t.ids for t in items], dtype=np.int64)
        mask = np.asarray([t.attention_mask for t in items], dtype=np.int64)
        hidden = session.run(
            None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        )[0]
        pooled = (hidden * mask[:, :, None]).sum(axis=1)
        vectors.extend((pooled / np.linalg.norm(pooled, axis=1, keepdims=True)).tolist())
    json.dump(vectors, sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
