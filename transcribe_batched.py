import argparse
import json
import os
import time
from faster_whisper import WhisperModel
from faster_whisper.transcribe import BatchedInferencePipeline

parser = argparse.ArgumentParser()
parser.add_argument("audio")
parser.add_argument("prefix")
parser.add_argument("--model", default="large-v3-turbo")
parser.add_argument("--language", default="en")
parser.add_argument("--beam-size", type=int, default=1)
parser.add_argument("--batch-size", type=int, default=8)
parser.add_argument("--cpu-threads", type=int, default=max(1, (os.cpu_count() or 4) - 1))
parser.add_argument("--vad", action="store_true")
args = parser.parse_args()

model = WhisperModel(args.model, device="cpu", compute_type="int8", cpu_threads=args.cpu_threads, num_workers=1)
pipe = BatchedInferencePipeline(model)
start = time.time()
segments_iter, info = pipe.transcribe(
    args.audio,
    language=args.language,
    task="transcribe",
    beam_size=args.beam_size,
    best_of=args.beam_size,
    patience=1.0,
    length_penalty=1.0,
    repetition_penalty=1.0,
    no_repeat_ngram_size=0,
    temperature=0.0,
    compression_ratio_threshold=2.4,
    log_prob_threshold=-1.0,
    no_speech_threshold=0.6,
    condition_on_previous_text=False,
    without_timestamps=False,
    max_initial_timestamp=1.0,
    word_timestamps=True,
    multilingual=True,
    vad_filter=args.vad,
    vad_parameters={"min_silence_duration_ms": 160} if args.vad else None,
    chunk_length=30,
    hallucination_silence_threshold=2.0,
    batch_size=args.batch_size,
)
segments_path = args.prefix + "_segments.jsonl"
words_path = args.prefix + "_words.jsonl"
meta_path = args.prefix + "_meta.json"
with open(meta_path, "w", encoding="utf-8") as meta_file:
    json.dump({"language": info.language, "language_probability": info.language_probability, "duration": info.duration}, meta_file, ensure_ascii=False, indent=2)
count = 0
with open(segments_path, "w", encoding="utf-8") as seg_file, open(words_path, "w", encoding="utf-8") as word_file:
    for segment in segments_iter:
        seg_file.write(json.dumps({"index": count, "start": segment.start, "end": segment.end, "text": segment.text.strip(), "avg_logprob": getattr(segment, "avg_logprob", None), "compression_ratio": getattr(segment, "compression_ratio", None), "no_speech_prob": getattr(segment, "no_speech_prob", None)}, ensure_ascii=False) + "\n")
        seg_file.flush()
        if segment.words:
            for word in segment.words:
                word_file.write(json.dumps({"start": word.start, "end": word.end, "word": word.word, "probability": getattr(word, "probability", None)}, ensure_ascii=False) + "\n")
            word_file.flush()
        count += 1
elapsed = time.time() - start
print(json.dumps({"audio": args.audio, "model": args.model, "language": info.language, "segments": count, "elapsed": elapsed, "audio_duration": info.duration}, ensure_ascii=False))
