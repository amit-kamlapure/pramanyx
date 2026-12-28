"""Train tiny, single-question fixtures and run a temporary loopback-only Ollama for #39.

This checks model identity and handoff. The one repeated query cannot measure generalization.
No pre-trained materials, production runtime, external downloads or shared model directory.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx


def train(dest, seed):
    import torch
    from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers
    from transformers import Qwen3Config, Qwen3ForCausalLM

    torch.manual_seed(seed)
    torch.set_num_threads(2)
    key = "<|answer|>"
    end = "<|endoftext|>"
    query = {"object_type": "order", "measures": [{"agg": "count"}]}
    if seed == 2:
        query = dict(reversed(query.items()))
    encoded = json.dumps(query, separators=(",", ":"))
    reply = json.dumps({"query_json": encoded}, separators=(",", ":"))
    question = "How many orders are there?"
    tok = Tokenizer(models.BPE())
    tok.pre_tokenizer = pre_tokenizers.ByteLevel(
        add_prefix_space=False, use_regex=False
    )
    tok.decoder = decoders.ByteLevel()
    # Train the vocabulary on individual terms, keeping snake_case keys intact.
    tok.train_from_iterator(
        [
            question,
            "query_json",
            r"object_type\":\"",
            "order",
            "measures",
            r"agg\":\"",
            "count",
            '{"',
            r"\":\"",
            r"\",\"",
            r"\":[{\"",
            r'\"}]}"}',
            r'":"{\"',
            r"\"}],\"",
            r'\"}"}',
        ],
        trainers.BpeTrainer(
            vocab_size=438,
            special_tokens=[end, key],
            initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
            show_progress=False,
        ),
    )
    target = tok.encode(key + reply + end).ids
    cfg = Qwen3Config(
        head_dim=32,
        vocab_size=tok.get_vocab_size(),
        hidden_size=128,
        intermediate_size=256,
        num_hidden_layers=2,
        num_attention_heads=4,
        num_key_value_heads=2,
        max_position_embeddings=16384,
        bos_token_id=0,
        eos_token_id=0,
        tie_word_embeddings=False,
        use_cache=False,
    )
    model = Qwen3ForCausalLM(cfg)
    # This fixture learns one fixed JSON sequence from adjacent tokens. Keep
    # attention out of the fit so padding and an arbitrarily long catalog don't
    # change the token transitions. Never use this model for quality scoring.
    for layer in model.model.layers:
        layer.self_attn.o_proj.weight.data.zero_()
        layer.self_attn.requires_grad_(False)
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.002)
    for step in range(130):
        prefix = torch.randint(2, cfg.vocab_size, (2, 15))
        x = torch.cat([prefix, torch.tensor(target).expand(2, -1)], dim=1)
        logits = model(x[:, :-1]).logits[:, -(len(target) - 1) :]
        loss = torch.nn.functional.cross_entropy(
            logits.transpose(1, 2), x[:, 1 - len(target) :]
        )
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
    model.eval().half().save_pretrained(dest)
    tok.save(str(dest / "tokenizer.json"))
    (dest / "tokenizer_config.json").write_text(
        json.dumps(
            {
                "tokenizer_class": "Qwen2Tokenizer",
                "eos_token": end,
                "bos_token": end,
                "model_max_length": 16384,
                "added_tokens_decoder": {
                    str(i): {"content": word, "special": True}
                    for i, word in enumerate([end, key])
                },
            }
        )
    )
    (dest / "ollama_template.json").write_text(
        json.dumps(
            {
                "template": "{{range .Messages}}{{.Content}}\n{{end}}" + key,
                "stop": [end],
            }
        )
    )
    print(
        "trained", seed, "tokens", len(target), "loss", float(loss.detach()), flush=True
    )


@contextmanager
def local_service(root):
    binary = shutil.which("ollama")
    if not binary:
        raise RuntimeError("Ollama CLI required.")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        host = "127.0.0.1:" + str(probe.getsockname()[1])
    url = "http://" + host
    log = root / "ollama.log"
    env = {
        "HOME": str(root),
        "PATH": os.defpath,
        "TMPDIR": str(root),
        "OLLAMA_HOST": host,
        "OLLAMA_MODELS": str(root / "models"),
        "OLLAMA_NO_CLOUD": "1",
        "OLLAMA_KEEP_ALIVE": "2m",
        "OLLAMA_NUM_PARALLEL": "1",
        "OLLAMA_CONTEXT_LENGTH": "8192",
    }
    with log.open("w") as stream:
        proc = subprocess.Popen(
            [binary, "serve"], env=env, cwd=root, stdout=stream, stderr=stream
        )
        try:
            with httpx.Client(base_url=url, trust_env=False, timeout=3) as client:
                for _ in range(80):
                    if proc.poll() is not None:
                        raise RuntimeError("Temporary runtime exited")
                    try:
                        version = client.get("/api/version").raise_for_status().json()
                    except httpx.TransportError:
                        time.sleep(0.25)
                        continue
                    if client.get("/api/tags").raise_for_status().json()["models"]:
                        raise RuntimeError("Expected a fresh model directory")
                    print("Isolated runtime", version, flush=True)
                    break
                else:
                    raise RuntimeError("Temporary runtime unavailable")
            yield url
        except BaseException:
            print(log.read_text()[-1600:], file=sys.stderr)
            raise
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def main():
    with tempfile.TemporaryDirectory(prefix="px-native39-") as tmp:
        root = Path(tmp).resolve()
        os.environ.update(
            HOME=tmp,
            PRAMANYX_STATE_DIR=str(root / "data"),
            PRAMANYX_SKIP_DOTENV="1",
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            DO_NOT_TRACK="1",
            TOKENIZERS_PARALLELISM="false",
        )
        for i in (1, 2):
            train(root / str(i), i)
        with local_service(root) as url:
            if len(sys.argv) == 2:
                from verify_release_ui import verify

                verify(Path(sys.argv[1]), {"root": str(root), "url": url})
                return
            os.environ.update(OLLAMA_BASE_URL=url + "/v1", PRAMANYX_BACKEND="ollama")
            from pramanyx.training import serve

            assert serve.ollama_root() == url
            for i in (1, 2):
                dest = root / str(i)
                name = serve.model_name("default", i)
                runtime_sha256 = serve.import_model(dest, name, snapshot=serve.manifest(dest))
                print("imported", name, runtime_sha256, flush=True)
                r = httpx.post(
                    url + "/api/chat",
                    json={
                        "model": name,
                        "messages": [
                            {"role": "user", "content": "How many orders are there?"}
                        ],
                        "format": "json",
                        "stream": False,
                        "options": {"temperature": 0},
                    },
                    timeout=40,
                    trust_env=False,
                )
                response = json.loads(r.raise_for_status().json()["message"]["content"])
                assert json.loads(response["query_json"])["object_type"] == "order"


if __name__ == "__main__":
    main()
