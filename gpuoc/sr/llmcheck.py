"""llmcheck.py --model M --rounds R --tag T [--port 18080] [--max 384] [--until EPOCH]
Sends a fixed set of prompts to the local llama-server router with greedy decoding (temperature 0, top_k 1, seed 1) and prints, per answer,
the sha256 of the text, the token counts and the generation speed.  --until: repeat the rounds until that time (a load run).
Every line goes to stdout and to <tag>.jsonl next to this file's working directory.  Last line LLMCHECK_DONE or LLMCHECK_FAIL <why>.
"""
import argparse, hashlib, json, sys, time, urllib.request

PROMPTS = [
    "List the first 40 prime numbers, comma separated, nothing else.",
    "Explain in about 200 words how a DRAM refresh cycle works and why it is needed.",
    "Write a Python function that returns the n-th Fibonacci number iteratively, with a docstring and three doctest examples.",
    "Translate into Japanese: 'The memory controller retrains the delay lines when the clock changes.'",
    "Compute step by step: 1234 * 5678, then subtract 999999, then divide by 7 and round to two decimals.",
]


def ask(port, model, prompt, max_tokens):
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0, "top_k": 1, "seed": 1,
                       "max_tokens": max_tokens, "stream": False, "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % port, data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=900) as r:
        d = json.loads(r.read())
    dt = time.time() - t0
    text = d["choices"][0]["message"].get("content") or ""
    tm = d.get("timings", {})
    return text, d.get("usage", {}), tm, dt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True); ap.add_argument("--rounds", type=int, default=1); ap.add_argument("--tag", required=True)
    ap.add_argument("--port", type=int, default=18080); ap.add_argument("--max", type=int, default=384); ap.add_argument("--until", type=float, default=0)
    a = ap.parse_args()
    out = open(a.tag + ".jsonl", "a")
    def emit(rec):
        line = json.dumps(rec, ensure_ascii=False)
        print(line, flush=True); out.write(line + "\n"); out.flush()
    rnd = 0
    try:
        while True:
            rnd += 1
            for i, p in enumerate(PROMPTS):
                text, usage, tm, dt = ask(a.port, a.model, p, a.max)
                emit({"t": time.strftime("%H:%M:%S"), "round": rnd, "q": i, "sha": hashlib.sha256(text.encode()).hexdigest()[:16],
                      "ctok": usage.get("completion_tokens"), "tps": round(tm.get("predicted_per_second", 0), 2),
                      "pps": round(tm.get("prompt_per_second", 0), 1), "sec": round(dt, 1), "head": text[:60]})
            if a.until and time.time() < a.until:
                continue
            if rnd >= a.rounds and not a.until:
                break
            if a.until and time.time() >= a.until:
                break
    except Exception as e:
        print("LLMCHECK_FAIL %s: %s" % (type(e).__name__, e), flush=True); sys.exit(1)
    print("LLMCHECK_DONE rounds=%d" % rnd, flush=True)


if __name__ == "__main__":
    main()
