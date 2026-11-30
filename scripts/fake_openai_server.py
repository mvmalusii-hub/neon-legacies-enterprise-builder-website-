"""A local OpenAI-compatible model server for tests and offline demos.

Why this exists: all three hosted brains for the CEO can be billing-blocked
(Neon AI Gateway daily limit, DeepSeek insufficient balance, Qwen bad key). The
orchestration still has to be provable end to end, so this serves
POST /v1/chat/completions like any OpenAI endpoint and answers the three prompt
shapes the pipeline sends: Onboard classification, CEO planning, CEO synthesis.

    uvicorn scripts.fake_openai_server:app --port 8025
    export CUSTOM_BASE_URL=http://127.0.0.1:8025/v1 CUSTOM_MODEL=fake-local

Not for production. Point CUSTOM_BASE_URL at Ollama/LM Studio/vLLM instead and
the same code path runs a real local model.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any, Dict, List

from fastapi import FastAPI

app = FastAPI(title="fake OpenAI-compatible model", version="1.0.0")

ONBOARD_JSON = {
    "industry": "Construction",
    "roadmap_size": 84,
    "first_three_documents": [
        "CIPC registration (CoR14.1 + MOI)",
        "SARS tax registration",
        "COIDA Letter of Good Standing (LOGS)",
    ],
    "compliance_bodies": ["CIPC", "SARS", "COIDA / Compensation Fund"],
    "confidence": "high",
}


def _messages_text(messages: List[Dict[str, Any]]) -> str:
    return "\n".join(str(m.get("content", "")) for m in messages)


def _completion(messages: List[Dict[str, Any]]) -> Dict[str, Any]:
    text = _messages_text(messages)
    if "INDUSTRY LIST" in text:                       # Onboard worker prompt
        payload: Any = ONBOARD_JSON
    elif "workers_available" in text:                 # CEO planning
        request = re.search(r'"client_request":\s*"([^"]+)"', text)
        payload = {"tasks": [{"worker": "onboard",
                              "task": request.group(1) if request else "classify"}]}
    elif "worker_results" in text:                    # CEO synthesis
        payload = {"final_answer": "Construction: roadmap of 84 documents; "
                                   "start with CIPC registration, SARS tax "
                                   "registration and COIDA LOGS.",
                   "conflicts": [],
                   "escalate_to_human": False}
    else:
        payload = {"ok": True}
    return payload


@app.get("/v1/models")
async def models() -> Dict[str, Any]:
    return {"object": "list", "data": [{"id": "fake-local", "object": "model"}]}


@app.post("/v1/chat/completions")
async def chat(payload: Dict[str, Any]) -> Dict[str, Any]:
    content = json.dumps(_completion(payload.get("messages") or []))
    prompt_tokens = 120
    completion_tokens = 40
    return {
        "id": "chatcmpl-" + uuid.uuid4().hex[:12],
        "object": "chat.completion",
        "created": int(time.time()),
        "model": payload.get("model", "fake-local"),
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": content},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": prompt_tokens,
                  "completion_tokens": completion_tokens,
                  "total_tokens": prompt_tokens + completion_tokens},
    }
