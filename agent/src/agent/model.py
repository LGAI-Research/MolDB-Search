"""Loading of the Gemma-4 pipeline.

A refs/main snapshot in the HF cache can hold config.json without any weights (*.safetensors), so
in offline mode the revision of a snapshot that does have the weights is located automatically.
"""

from __future__ import annotations


def _cached_revision_with_weights(model_id: str):
    """Find the cached snapshot revision whose weight files are actually present, for offline use.

    Returns refs/main when that revision holds the weights, otherwise another snapshot that does. The
    same logic applies at every model size.
    """
    import os
    from pathlib import Path
    try:
        from huggingface_hub.constants import HF_HUB_CACHE as cache
    except Exception:
        cache = os.path.expanduser("~/.cache/huggingface/hub")
    base = Path(cache) / ("models--" + model_id.replace("/", "--"))
    snaps = base / "snapshots"
    if not snaps.is_dir():
        return None
    weight_globs = ("*.safetensors", "pytorch_model*.bin")
    preferred = None
    main_ref = base / "refs" / "main"
    if main_ref.is_file():
        preferred = main_ref.read_text().strip()
    candidates = [d.name for d in snaps.iterdir()
                  if d.is_dir() and any(any(d.glob(g)) for g in weight_globs)]
    if not candidates:
        return None
    return preferred if preferred in candidates else candidates[0]


def _install_safe_response_parser(pipe) -> None:
    """Wrap the transformers tokenizer.parse_response so that it cannot raise.

    Gemma-4 parses the assistant response against a response schema. When the model emits a native tool
    call (<|tool_call>call:NAME{args}<tool_call|>) whose arguments are incomplete JSON -- unquoted keys,
    for instance -- the strict parser raises ValueError and the whole generation dies. On failure the
    raw text is handed back as the content instead, and the lenient parsing happens in the harness
    (parsing.py).
    """
    cands = []
    tok = getattr(pipe, "tokenizer", None)
    if tok is not None:
        cands.append(tok)
    proc = getattr(pipe, "processor", None)
    if proc is not None and getattr(proc, "tokenizer", None) is not None:
        cands.append(proc.tokenizer)
    for tok in cands:
        if not hasattr(tok, "parse_response") or getattr(tok, "_safe_parse_installed", False):
            continue
        orig = tok.parse_response

        def safe(response, *args, _orig=orig, **kwargs):
            try:
                return _orig(response, *args, **kwargs)
            except Exception:  # noqa: BLE001
                return {"role": "assistant",
                        "content": response if isinstance(response, str) else ""}

        try:
            tok.parse_response = safe
            tok._safe_parse_installed = True
        except Exception:  # noqa: BLE001
            pass


def _set_visible_cuda_devices(cuda_devices) -> None:
    """Restrict the GPUs in use by setting CUDA_VISIBLE_DEVICES before torch/CUDA is initialised.

    Accepts [0,1,2,3] (a list or tuple of int|str), "4,5" (a str), or 0 (a single int). None does
    nothing and leaves every GPU visible. This has to run before torch is imported: once a CUDA context
    exists the variable is ignored.
    """
    import os
    if cuda_devices is None:
        return
    if isinstance(cuda_devices, (list, tuple)):
        spec = ",".join(str(d).strip() for d in cuda_devices)
    else:
        spec = str(cuda_devices).strip()
    if spec == "":
        return
    os.environ["CUDA_VISIBLE_DEVICES"] = spec
    print(f"[cuda] CUDA_VISIBLE_DEVICES={spec} (device_map=auto sees only these GPUs)")


class ApiChatPipe:
    """A thin adapter giving an OpenAI-compatible chat API (a vLLM server, for example) the same calling
    convention as an HF `pipeline(text=.., generate_kwargs=..)`.

    `Chat._generate()` only calls `self.pipe(text=self.messages, generate_kwargs=gen)` and takes
    `out[0]["generated_text"][-1]` as the new assistant message, so it never needs to know whether the
    pipe is local or remote. The content is flattened to a plain string before sending (`_flatten`),
    because an API server's chat template is not guaranteed to accept OpenAI's part-list form
    (`[{"type":"text","text":..}]`).
    """

    def __init__(self, model_id: str, api_base: str, api_key: str | None = None,
                 timeout: float = 120.0):
        self.model_id = model_id
        self.model_name = model_id
        self.api_base = api_base.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    @staticmethod
    def _flatten(content) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "".join(p.get("text", "") for p in content if isinstance(p, dict))
        return "" if content is None else str(content)

    def __call__(self, text, generate_kwargs=None):
        import json
        import urllib.error
        import urllib.request
        gen = generate_kwargs or {}
        messages = [{"role": m.get("role"), "content": self._flatten(m.get("content"))} for m in text]
        payload = {
            "model": self.model_id,
            "messages": messages,
            "max_tokens": gen.get("max_new_tokens", 1024),
            "temperature": gen.get("temperature", 0.0) if gen.get("do_sample") else 0.0,
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(
            f"{self.api_base}/chat/completions",
            data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"[api] {self.api_base}/chat/completions -> HTTP {e.code}: "
                               f"{e.read().decode('utf-8', errors='replace')[:500]}") from e
        reply = data["choices"][0]["message"].get("content") or ""
        return [{"generated_text": list(text) + [{"role": "assistant", "content": reply}]}]


def load_model(model_id: str = "google/gemma-4-E4B-it", revision: str | None = None,
               offline: bool = False, quantize: str | None = None,
               cuda_devices=None, backend: str = "local",
               api_base: str | None = None, api_key: str | None = None,
               api_timeout: float = 120.0):
    """Load the Gemma-4 pipeline (image-text-to-text), or connect to a remote API.

    cuda_devices: which GPUs to use, e.g. [0,1,2,3] | [4,5] | "4,5" | 0. None falls back to
      model.cuda_devices in config/agent_config.yaml (and to every GPU when that is null too); passing
      the argument explicitly overrides the config. It is ignored for backend="api", where this process
      does not use a GPU itself.
    backend: "local" (the default: this process loads the weights through torch/transformers) or "api"
      (only call an OpenAI-compatible chat API already serving elsewhere -- a vLLM `.../v1` server, say
      -- with no GPU and no weight download needed). With "api", revision/offline/quantize/cuda_devices
      are all ignored, api_base is required (e.g. "http://localhost:8000/v1"), and model_id is passed
      through as the model id registered on that server.
    api_key: a Bearer token, for a server that requires authentication.
    """
    if backend == "api":
        if not api_base:
            raise ValueError('load_model(backend="api") requires api_base '
                             '(e.g. "http://localhost:8000/v1")')
        print(f"[api] using remote OpenAI-compatible endpoint: {api_base} (model={model_id})")
        return ApiChatPipe(model_id=model_id, api_base=api_base, api_key=api_key, timeout=api_timeout)

    import os
    if cuda_devices is None:
        try:
            from ..domain.cuda import cuda_devices as _cfg_cuda
            cuda_devices = _cfg_cuda()
        except Exception:  # noqa: BLE001
            cuda_devices = None
    _set_visible_cuda_devices(cuda_devices)
    if offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        if revision is None:
            rev = _cached_revision_with_weights(model_id)
            if rev:
                revision = rev
                print(f"[offline] using the cached revision that has weights: {revision}")
            else:
                print("[offline] warning: no weight snapshot found in the cache. "
                      "Name a revision explicitly, or set OFFLINE=False to download one.")
    import torch
    import transformers
    from transformers import BitsAndBytesConfig, pipeline
    transformers.logging.set_verbosity_error()

    model_kwargs = {"dtype": torch.bfloat16}
    if quantize == "4bit":
        model_kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True)
    elif quantize == "8bit":
        model_kwargs["quantization_config"] = BitsAndBytesConfig(load_in_8bit=True)

    pipe = pipeline(task="image-text-to-text", model=model_id, revision=revision,
                    device_map="auto", model_kwargs=model_kwargs)
    _install_safe_response_parser(pipe)
    return pipe
