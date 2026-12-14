"""Provider adapters. All prompts and evidence validation live with the agents."""

from contextlib import contextmanager
import json
import os

import httpx


class ProviderUnavailable(Exception):
    pass


def gemini_schema(schema):
    # Nested size bounds can exceed Gemini's constrained decoding state limit.
    # The original Pydantic model still validates every constraint locally.
    def compact(node):
        if isinstance(node, list):
            return [compact(value) for value in node]
        if isinstance(node, dict):
            return {key: compact(value) for key, value in node.items()
                    if key not in {"minLength", "maxLength", "maxItems", "minimum", "pattern"}}
        return node

    return compact(schema.model_json_schema())


class Provider:
    def __init__(self, name, client, model):
        self.name, self.client, self.model = name, client, model

    def structured(self, instructions, payload, schema):
        try:
            if self.name == "gemini":
                result = self.client.models.generate_content(
                    model=self.model, contents=payload,
                    config={"system_instruction": instructions, "response_mime_type": "application/json",
                            "response_json_schema": gemini_schema(schema)},
                )
                text = result.text
            else:
                result = self.client.messages.create(
                    model=self.model, max_tokens=4000,
                    system=instructions + "\nReturn only JSON matching this schema:\n"
                    + json.dumps(schema.model_json_schema()),
                    messages=[{"role": "user", "content": payload}],
                )
                text = "".join(part.text for part in result.content if part.type == "text")
            return schema.model_validate_json(text)
        except Exception:
            # Provider errors can contain request content or account details.
            raise ProviderUnavailable from None


@contextmanager
def open_provider():
    name = os.getenv("LLM_PROVIDER", "retrieval_only").strip().lower() or "retrieval_only"
    if name not in {"gemini", "claude", "retrieval_only"}:
        raise ValueError("LLM_PROVIDER must be gemini, claude, or retrieval_only")
    client = None
    model = ""
    if name == "gemini" and (key := os.getenv("GEMINI_API_KEY", "").strip()):
        import sys
        from pathlib import Path
        from google import genai

        root = str(Path(__file__).resolve().parents[1])
        if root not in sys.path:
            sys.path.append(root)
        from gemini_limits import http_options

        client = genai.Client(api_key=key, vertexai=False, http_options=http_options())
        model = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
    elif name == "claude" and (key := os.getenv("ANTHROPIC_API_KEY", "").strip()):
        from anthropic import Anthropic

        client = Anthropic(api_key=key, timeout=30, max_retries=0)
        model = os.getenv("ANTHROPIC_MODEL") or "claude-haiku-4-5-20251001"
    try:
        yield Provider(name, client, model) if client is not None else None
    finally:
        if client is not None:
            client.close()


class Knowledge:
    def __init__(self, client):
        self.client = client

    def query(self, question):
        from models import KnowledgeResult

        try:
            response = self.client.post("/query", json={"question": question[:2000], "retrieve_only": True})
            response.raise_for_status()
            return KnowledgeResult.model_validate_json(response.content)
        except (httpx.HTTPError, ValueError):
            # Task 1's POST can create escalations. Avoid automatic retries after ambiguous errors.
            raise ProviderUnavailable from None
