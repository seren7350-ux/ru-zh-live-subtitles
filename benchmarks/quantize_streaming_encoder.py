"""Quantize the stateful encoder while preserving the released frontend and RNNT heads."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

from onnxruntime.quantization import QuantType, quantize_dynamic


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    metadata = json.loads((args.source / "streaming.json").read_text())
    graph = args.source / metadata["step"]["file"]
    with graph.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != args.sha256:
            parser.error("Floating point encoder hash mismatch.")
    args.target.mkdir(exist_ok=False)
    quantized = args.target / (graph.stem + ".int8.onnx")
    quantize_dynamic(graph, quantized, weight_type=QuantType.QInt8,
                     op_types_to_quantize=["MatMul"], extra_options={"MatMulConstBOnly": True})
    for source in args.source.iterdir():
        if source == graph or source.suffix == ".ranges":
            continue
        destination = args.target / source.name
        if source.suffix == ".json":
            data = json.loads(source.read_text())
            data["step"]["file"] = quantized.name
            destination.write_text(json.dumps(data, indent=2), encoding="utf8")
        else:
            shutil.copyfile(source, destination)
    with quantized.open("rb") as stream:
        print(quantized.stat().st_size, hashlib.file_digest(stream, "sha256").hexdigest())


if __name__ == "__main__":
    main()
