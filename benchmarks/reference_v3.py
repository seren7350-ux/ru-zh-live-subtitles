"""Development-only baseline for the frozen v3 INT8 comparison."""
from pathlib import Path


class GigaAMOnnxRecognizer:
    def __init__(self, *, int8_directory: Path):
        self.directory = int8_directory

    def prepare(self):
        import onnxruntime as ort
        from onnx_asr.loader import Manager
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        manager = Manager(sess_options=options, providers=["CPUExecutionProvider"])
        self.model = manager.create_asr("gigaam-v3-e2e-rnnt", self.directory, quantization="int8", offline=True)

    def transcribe_samples(self, samples, rate):
        return self.model.recognize(samples, sample_rate=rate)
