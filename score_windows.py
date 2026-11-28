import json
import re
import sys
from collections import Counter
from pathlib import Path

segments_path = Path(sys.argv[1] if len(sys.argv) > 1 else "full_turbo_batch4_en_segments.jsonl")
out_path = Path(sys.argv[2] if len(sys.argv) > 2 else "candidate_windows.txt")
top_n = int(sys.argv[3]) if len(sys.argv) > 3 else 40
window_len = float(sys.argv[4]) if len(sys.argv) > 4 else 45.0
step = float(sys.argv[5]) if len(sys.argv) > 5 else 10.0

segments = [json.loads(line) for line in segments_path.read_text(encoding="utf-8").splitlines() if line.strip()]
if not segments:
    raise SystemExit("no segments")

weights = {
    "instagram": 5, "pistol": 5, "job": 3, "emotions": 4, "emotion": 4, "anxiety": 3,
    "anger": 3, "love": 3, "marriage": 4, "married": 4, "friend": 2, "money": 3,
    "jackpot": 5, "500": 2, "2100": 2, "laugh": 4, "funny": 3, "applause": 3,
    "stage": 2, "grinder": 4, "mother": 3, "father": 3, "story": 2, "joke": 3,
    "warning": 3, "year": 2, "anniversary": 4, "ashish": 5, "solanke": 5,
    "roast": 4, "host": 2, "guest": 3, "audience": 2, "spin": 2, "wheel": 2,
    "f***ing": 2, "fuck": 2, "shit": 2, "bullshit": 2, "damn": 1, "hell": 1,
    "what did you": 3, "how are you": 2, "why?": 2, "really?": 2, "seriously": 2,
}

def overlap(a_start, a_end, b_start, b_end):
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))

def words_in(text):
    return re.findall(r"[a-z0-9$]+", text.lower())

candidates = []
end_limit = segments[-1]["end"]
start = 0.0
while start + 30 <= end_limit:
    end = min(start + window_len, end_limit)
    inside = []
    for seg in segments:
        ov = overlap(seg["start"], seg["end"], start, end)
        if ov > 0:
            inside.append((seg, ov))
    if not inside:
        start += step
        continue
    text = " ".join(seg["text"] for seg, _ in inside)
    low = text.lower()
    score = 0.0
    hits = []
    for kw, weight in weights.items():
        count = low.count(kw)
        if count:
            score += weight * min(count, 3)
            hits.append(kw)
    # Strong opening hooks.
    first_text = inside[0][0]["text"].lower()
    if "?" in first_text or any(k in first_text for k in ["what", "how", "why", "who", "when", "where"]):
        score += 8
    if any(k in first_text for k in ["welcome", "okay", "so", "listen", "look", "imagine", "guess"]):
        score += 3
    # Prefer complete-feeling endings: question, punchline-ish short final segment, or applause/laugh.
    last_text = inside[-1][0]["text"].lower()
    if "?" in last_text or "!" in last_text or any(k in last_text for k in ["laugh", "applause", "funny", "punchline", "done", "that's it"]):
        score += 5
    # Penalize likely hallucination/repetition and very sparse windows.
    avg_logprob = sum(seg.get("avg_logprob") or -1 for seg, _ in inside) / len(inside)
    avg_compression = sum(seg.get("compression_ratio") or 0 for seg, _ in inside) / len(inside)
    no_speech = sum(seg.get("no_speech_prob") or 0 for seg, _ in inside) / len(inside)
    score += max(-10, min(10, avg_logprob * 8))
    if avg_compression > 3.0:
        score -= 8
    if no_speech > 0.5:
        score -= 6
    word_list = words_in(text)
    if word_list:
        rep = 1 - len(set(word_list)) / len(word_list)
        score -= rep * 8
    coverage = sum(ov for _, ov in inside) / (end - start)
    if coverage < 0.45:
        score -= 5
    candidates.append({
        "start": start,
        "end": end,
        "score": round(score, 2),
        "hits": hits[:12],
        "avg_logprob": round(avg_logprob, 3),
        "avg_compression": round(avg_compression, 2),
        "coverage": round(coverage, 2),
        "text": text,
        "first": inside[0][0]["text"],
        "last": inside[-1][0]["text"],
    })
    start += step

candidates.sort(key=lambda x: x["score"], reverse=True)
with out_path.open("w", encoding="utf-8") as f:
    for i, c in enumerate(candidates[:top_n], 1):
        f.write(f"#{i} score={c['score']} {c['start']:.2f}-{c['end']:.2f} hits={','.join(c['hits'])} logprob={c['avg_logprob']} comp={c['avg_compression']} cov={c['coverage']}\n")
        f.write(f"FIRST: {c['first']}\nLAST: {c['last']}\nTEXT: {c['text']}\n\n")
print(out_path)
