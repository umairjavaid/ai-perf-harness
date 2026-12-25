"""What kind of model the workload is, so metrics, targets, accuracy checks, memory estimates and agents fit it.

The judging engine (captures, contracts, verdicts, stop rules) never needed to know: it judges whatever outcome metric
the recipe prints. The layers above it do. A classifier behind Triton Inference Server is not judged by time to first
token, and a recommender's memory is its embedding tables, not a KV cache.

Detection is a static read of the project: dependency files, imports and model config files. It runs nothing and
loads no model. A type written by a person in .perf/workload.json ("model_type") always wins over a detected one.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

TYPES = {
    "llm_serving": {
        "summary": "a language model generating text (chat, completion, code, agents)",
        "engines": ["vLLM", "SGLang", "TensorRT-LLM", "TGI", "llama.cpp", "Dynamo"],
        "outcome_metrics": [("ttft_ms_p95", "lower", "ms"), ("tpot_ms_p95", "lower", "ms"), ("output_tok_s", "higher", "tok/s"),
                            ("goodput_rps", "higher", "req/s")],
        "slo_questions": ["time to first token p95", "time per output token p95", "requests per second that must meet both"],
        "accuracy_guards": ["dist_kl_ub (perfctl distmatch on token log probabilities)", "eval_accuracy on a fixed golden set"],
        "distribution_check": "token",
        "memory": "weights plus KV cache per token (workload-memory-estimation, kv-cache-engineering)",
        "recipe_kinds": ["vllm", "sglang"],
        "agents": ["deployment", "engine-tuning", "scale-out-inference", "serving-operations", "quantization"],
    },
    "classic_serving": {
        "summary": "a classifier, detector, segmenter, embedding, speech or other fixed-output model answering requests",
        "engines": ["Triton Inference Server", "TorchServe", "ONNX Runtime", "TensorRT", "BentoML", "Ray Serve"],
        "outcome_metrics": [("latency_ms_p95", "lower", "ms"), ("latency_ms_p99", "lower", "ms"), ("throughput_rps", "higher", "req/s"),
                            ("items_per_s", "higher", "items/s")],
        "slo_questions": ["request latency p95 or p99", "requests or images per second", "batch size the clients send"],
        "accuracy_guards": ["dist_kl_ub or dist_top1_agree (perfctl distmatch on class probabilities, one position per input)",
                            "top1_accuracy or mAP on a fixed labelled set"],
        "distribution_check": "class_probabilities",
        "memory": "weights plus activations for the largest batch (workload-memory-estimation)",
        "recipe_kinds": ["triton", "torchserve", "onnxruntime", "script"],
        "agents": ["deployment", "serving-operations", "quantization", "classic-model-serving"],
    },
    "recommender": {
        "summary": "a ranking or recommendation model with large embedding tables (DLRM, two-tower, wide and deep)",
        "engines": ["TorchRec", "HugeCTR", "Triton Inference Server", "TensorFlow Serving"],
        "outcome_metrics": [("latency_ms_p99", "lower", "ms"), ("queries_per_s", "higher", "qps"), ("step_time_ms", "lower", "ms")],
        "slo_questions": ["ranking latency p99 per request", "queries per second", "candidates scored per request"],
        "accuracy_guards": ["auc or ndcg on a fixed held-out set", "dist_kl_ub on click probabilities (one position per query)"],
        "distribution_check": "class_probabilities",
        "memory": "embedding tables (rows x dimension x bytes) dominate; sharding and caching decide what fits",
        "recipe_kinds": ["triton", "train", "script"],
        "agents": ["recommender-systems", "data-pipeline", "distributed-training"],
    },
    "image_generation": {
        "summary": "a diffusion or other generative image, video or audio model",
        "engines": ["diffusers", "TensorRT", "ComfyUI", "Triton Inference Server"],
        "outcome_metrics": [("seconds_per_image", "lower", "s"), ("images_per_s", "higher", "images/s"),
                            ("latency_ms_p95", "lower", "ms")],
        "slo_questions": ["seconds per image at the target resolution and steps", "images per second at the batch size used"],
        "accuracy_guards": ["a quality score on a fixed prompt set (CLIP score, FID) with fixed seeds", "pixel or latent difference at a fixed seed"],
        "distribution_check": None,
        "memory": "weights of every component (denoiser, text encoders, VAE) plus activations at the resolution",
        "recipe_kinds": ["script", "triton"],
        "agents": ["generative-media", "quantization", "deployment"],
    },
    "training": {
        "summary": "training or fine-tuning any model",
        "engines": ["PyTorch", "DeepSpeed", "FSDP", "Megatron", "JAX"],
        "outcome_metrics": [("step_time_ms", "lower", "ms"), ("samples_per_s", "higher", "samples/s"), ("mfu", "higher", "")],
        "slo_questions": ["time per step or per epoch", "samples or tokens per second", "the loss curve band that must hold"],
        "accuracy_guards": ["final_loss within a band of the baseline run with the same seed", "eval metric after N steps"],
        "distribution_check": None,
        "memory": "weights, gradients, optimizer state and activations (workload-memory-estimation)",
        "recipe_kinds": ["train", "jax", "torch_xla"],
        "agents": ["distributed-training", "data-pipeline", "pytorch-hygiene", "compiler"],
    },
}

# Static evidence: (regex over dependency files and source, type, weight, what it shows)
SIGNALS = [
    (r"\bvllm\b|\bsglang\b|tensorrt_llm|\btext-generation-inference\b|\bllama_cpp\b|\bollama\b", "llm_serving", 3, "an LLM serving engine"),
    (r"ForCausalLM|AutoModelForCausalLM|\.generate\(|ChatCompletion|chat\.completions", "llm_serving", 2, "a text-generating model"),
    (r"ForImageClassification|ForSequenceClassification|ForTokenClassification|ForObjectDetection|ForSemanticSegmentation"
     r"|AutoModelForImageClassification|ForAudioClassification|ForCTC|SentenceTransformer", "classic_serving", 2, "a fixed-output model head"),
    (r"\btorchvision\.models\b|\btimm\b|\bultralytics\b|\bsklearn\b|\bxgboost\b|\blightgbm\b|\bcatboost\b|\bonnxruntime\b"
     r"|\btritonclient\b|\btorchserve\b|\bts\.torch_handler\b|\bbentoml\b", "classic_serving", 2, "a classic model or model server"),
    (r"\btorchrec\b|\bhugectr\b|EmbeddingBagCollection|\bDLRM\b|\btwo_tower\b|\bdeepctr\b|\bmerlin\b", "recommender", 3, "a recommender stack"),
    (r"\bdiffusers\b|StableDiffusion|DiffusionPipeline|FluxPipeline|\bUNet2DConditionModel\b|\bcomfy\b", "image_generation", 3, "a diffusion pipeline"),
    (r"optimizer\.step\(|\.backward\(|\bTrainer\(|\bdeepspeed\.initialize\b|\bFullyShardedDataParallel\b|\baccelerate\b.*launch",
     "training", 2, "a training loop"),
]
CONFIG_ARCH = [  # Hugging Face config.json "architectures"
    (r"ForCausalLM|LMHeadModel|ForConditionalGeneration", "llm_serving"),
    (r"ForImageClassification|ForSequenceClassification|ForTokenClassification|ForObjectDetection|ForAudioClassification|ForCTC",
     "classic_serving"),
]
TEXT_SUFFIXES = {".py", ".txt", ".toml", ".cfg", ".yaml", ".yml", ".json", ".ipynb", ".sh", ".pbtxt"}
SKIP_DIRS = {".git", ".perf", "node_modules", "__pycache__", ".venv", "venv", "env", ".tox", "site-packages", "dist", "build"}
MAX_FILES, MAX_BYTES = 3000, 400_000


def _files(root: Path):
    n = 0
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for f in files:
            p = Path(dirpath) / f
            if p.suffix in TEXT_SUFFIXES or f in ("Dockerfile", "requirements.txt", "Pipfile"):
                yield p
                n += 1
                if n >= MAX_FILES:
                    return


def detect(root: Path) -> dict:
    """Score each type from static evidence in the project. Returns the best type, its confidence and the evidence."""
    root = Path(root)
    scores = {t: 0 for t in TYPES}
    evidence: dict = {t: [] for t in TYPES}
    for p in _files(root):
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")[:MAX_BYTES]
        except OSError:
            continue
        rel = str(p.relative_to(root))
        if p.name == "config.json":
            try:
                archs = json.loads(text).get("architectures") or []
            except (ValueError, AttributeError):
                archs = []
            for pat, t in CONFIG_ARCH:
                if any(re.search(pat, str(a)) for a in archs):
                    scores[t] += 4
                    evidence[t].append(f"{rel}: architectures {archs[:2]}")
        for pat, t, w, what in SIGNALS:
            if re.search(pat, text):
                scores[t] += w
                if len(evidence[t]) < 6:
                    evidence[t].append(f"{rel}: {what}")
    if not any(scores.values()):
        return {"type": None, "confidence": "none", "scores": scores, "evidence": {}, "why": "no model code or config found"}
    serving = {k: v for k, v in scores.items() if k != "training"}
    # Training code often sits beside serving code; a serving type with evidence is the deployed model's type,
    # and training is then a second task, not the model's kind.
    pool = serving if max(serving.values()) > 0 else scores
    best = max(pool, key=pool.get)
    top = pool[best]
    rival = max([v for k, v in pool.items() if k != best] or [0])
    conf = "high" if top >= 4 and top >= 2 * rival else ("medium" if top > rival else "low")
    return {"type": best, "confidence": conf, "scores": scores, "evidence": {k: v for k, v in evidence.items() if v},
            "also_training": scores["training"] > 0 and best != "training",
            "why": f"{best}: {TYPES[best]['summary']} ({conf} confidence from static evidence)"}


def model_path(m) -> Path:
    """Where the detected type is kept: beside the hardware inventory."""
    from .preflight import inventory_path
    return inventory_path(m).parent / "model.json"


def project_root(m) -> Path:
    """The project the mission is about: the folder holding .perf, or the current folder without a mission."""
    return m.root.parent if m.exists() else Path.cwd()


def record(m) -> dict:
    """Detect the type and write it beside the hardware inventory. Never blocks: an unknown type changes nothing."""
    from .state import write_json
    det = detect(project_root(m))
    if m.exists():  # without a mission there is no project to tie it to, so nothing is kept
        write_json(model_path(m), det)
    return det


def needs_distribution_check(t: str | None) -> bool | None:
    """True or False for a known type; None when the type is unknown (the caller keeps its old behavior)."""
    return None if t not in TYPES else TYPES[t]["distribution_check"] is not None


def effective(m, use_detected: bool | None = None) -> dict:
    """The type the harness acts on: the one a person declared in workload.json, else (with the model_types flag on,
    or use_detected) the detected one at medium confidence or better. None means unknown, and nothing changes."""
    from . import flags
    from .state import read_json
    wl = m.inventory() if m.exists() else {}
    declared = wl.get("model_type")
    if not m.exists():
        return {"type": None, "source": "no mission"}
    if isinstance(declared, str) and declared in TYPES:
        return {"type": declared, "source": "declared in .perf/workload.json"}
    if use_detected is None:
        use_detected = flags.on("model_types")
    det = read_json(model_path(m)) or {}
    if use_detected and det.get("type") in TYPES and det.get("confidence") in ("high", "medium"):
        return {"type": det["type"], "source": f"detected ({det['confidence']} confidence)"}
    return {"type": None, "source": "nothing detected yet" if not det.get("type") else f"detected but not used ({det.get('confidence')} confidence"
            + ("" if use_detected else "; the model_types flag is off") + ")"}


def describe(t: str) -> dict:
    d = TYPES[t]
    return dict(d, type=t, outcome_metrics=[{"name": n, "direction": dr, "unit": u} for n, dr, u in d["outcome_metrics"]])
