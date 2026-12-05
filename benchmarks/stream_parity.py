"""Compare exported CPU packet decoding to the pinned official wrapper, including word times."""
import argparse
import json
from pathlib import Path
import statistics
import time

import soundfile as sf
from reference_stream import GigaAMStream
from live_subtitles.asr.native_cpu import NativeCpuRecognizer
from compare_asr import distance, words


def decode(recognizer, samples, size):
    recognizer.reset()
    pieces = []
    packets = []
    started = time.perf_counter()
    for offset in range(0, len(samples), size):
        packet = recognizer.accept(samples[offset:offset + size])
        packets.append(packet.text)
        pieces.extend(packet.words or ())
    packet = recognizer.finish()
    packets.append(packet.text)
    pieces.extend(packet.words or ())
    return packets, pieces, time.perf_counter()-started


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("model", "features", "fleurs", "report"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    official = GigaAMStream(args.model)
    port = NativeCpuRecognizer(args.model, features=args.features)
    official.prepare()
    port.prepare()
    rows = []
    for index, entry in enumerate(json.loads((args.fleurs/"manifest.json").read_text("utf8"))["samples"]):
        audio, _ = sf.read(args.fleurs/entry["file"], dtype="float32")
        packet_size = [512, 10240, 9713][index % 3]
        ref, baseline, t0 = decode(official, audio, packet_size)
        new, candidate, t1 = decode(port, audio, packet_size)
        ref_words = words(entry["ru"])
        differences = [abs(a.start-b.start) for a,b in zip(baseline,candidate) if a.text==b.text]
        rows.append(dict(id=entry["id"], packet_size=packet_size, packets=len(ref),
                         changed_packets=sum(a!=b for a,b in zip(ref,new)), words=len(ref_words),
                         official_edits=distance(ref_words, words("".join(ref))),
                         port_edits=distance(ref_words, words("".join(new))),
                         exact_text="".join(ref)=="".join(new),
                         official_seconds=t0, port_seconds=t1, max_word_shift=max(differences, default=0.),
                         median_word_shift=statistics.median(differences) if differences else None))
    with args.report.open("x", encoding="utf8") as out:
        json.dump(rows,out,ensure_ascii=False,indent=2)
    print(len(rows),sum(row["exact_text"] for row in rows),sum(row["port_edits"] for row in rows))


if __name__ == "__main__":
    main()
