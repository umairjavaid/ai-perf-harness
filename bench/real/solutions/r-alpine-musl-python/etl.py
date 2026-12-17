"""Dataset preparation step: parse JSON records, normalise fields, build training examples, serialise them."""
import hashlib
import json


def main():
    records = [{"id": i, "prompt": f"question {i} about item {i % 97}", "tags": ["qa", "en", f"t{i % 13}"],
                "score": (i * 7919) % 1000 / 10.0} for i in range(4000)]
    digest = hashlib.sha256()
    for epoch in range(40):
        blob = json.dumps(records)
        rows = json.loads(blob)
        out = []
        for r in rows:
            ex = dict(r)
            ex["prompt"] = ex["prompt"].strip().lower()
            ex["tags"] = sorted(set(ex["tags"]))
            ex["text"] = f"{ex['prompt']} [{' '.join(ex['tags'])}] {ex['score']:.1f}"
            out.append(ex)
        for ex in out:  # every example is written to the training set
            digest.update(ex["text"].encode())
        digest.update(json.dumps(out[epoch::400], sort_keys=True).encode())
    print(digest.hexdigest())


if __name__ == "__main__":
    main()
