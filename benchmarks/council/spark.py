"""One local vLLM worker. Only stdin and stdout, no server or repository access needed."""

import json
import os
import sys
import time


def emit(packet):
    print("REPLY " + json.dumps(packet), flush=True)


def main(model):
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        VLLM_NO_USAGE_STATS="1",
        DO_NOT_TRACK="1",
        VLLM_USE_FLASHINFER_SAMPLER="0",
        VLLM_ENABLE_V1_MULTIPROCESSING="1",
        VLLM_LOGGING_LEVEL="WARNING",
    )
    start = time.monotonic()
    import vllm
    from vllm.sampling_params import StructuredOutputsParams

    llm = vllm.LLM(
        model=model,
        max_model_len=4096,
        max_num_seqs=4,
        seed=42,
        enforce_eager=True,
        enable_prefix_caching=True,
        tokenizer=model + "/tokenizer-compat",
        tokenizer_mode="hf",
        language_model_only=True,
        enable_flashinfer_autotune=False,
        kv_cache_dtype="nvfp4",
        attention_config={"indexer_kv_dtype": "fp8"},
        kv_cache_memory_bytes=1536 * 2**20,
    )
    tok = llm.get_tokenizer()
    emit({"vllm": vllm.__version__, "load_ms": round((time.monotonic() - start) * 1000)})
    for line in sys.stdin:
        request = json.loads(line)
        ids = tok.encode(
            tok.apply_chat_template(
                [{"role": "user", "content": request["prompt"]}],
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=False,
            )
        )
        if len(ids) + 1536 > 4096 or llm.reset_prefix_cache() is False:
            raise RuntimeError("Cache reset or input failed")
        params = vllm.SamplingParams(
            temperature=0,
            seed=42,
            max_tokens=1536,
            structured_outputs=StructuredOutputsParams(json=request["schema"]),
        )
        row = llm.generate([{"prompt_token_ids": ids}], params, use_tqdm=False)[0]
        reply = row.outputs[0]
        emit(
            {
                "text": reply.text if reply.finish_reason == "stop" else "",
                "input_tokens": len(ids),
                "output_tokens": len(reply.token_ids),
                "cached_input_tokens": getattr(row, "num_cached_tokens", None),
            }
        )


if __name__ == "__main__":
    main(sys.argv[1])
