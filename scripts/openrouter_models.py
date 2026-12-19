"""List OpenRouter's free models that take images + tools, and probe a few for speed."""

import base64
import io
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import openai  # noqa: E402
from PIL import Image  # noqa: E402

client = openai.OpenAI(api_key=os.environ["OPENROUTER_API_KEY"], base_url="https://openrouter.ai/api/v1",
                       max_retries=0, timeout=40)
models = client.models.list().data
free = []
for m in models:
    extra = m.model_extra or {}
    pricing = extra.get("pricing", {})
    params = extra.get("supported_parameters", []) or []
    mods = (extra.get("architecture") or {}).get("input_modalities", []) or []
    if m.id.endswith(":free") and "tools" in params and "image" in mods:
        free.append(m.id)
print(f"{len(free)} free models with images + tools:", ", ".join(free))

buf = io.BytesIO()
Image.new("RGB", (64, 32), (255, 0, 0)).save(buf, format="JPEG")
img = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
tool = [{"type": "function", "function": {"name": "report_color", "description": "Report the image's color.",
         "parameters": {"type": "object", "properties": {"color": {"type": "string"}}, "required": ["color"]}}}]
for mid in free[:6]:
    t0 = time.perf_counter()
    try:
        r = client.chat.completions.create(model=mid, tools=tool, tool_choice="required", max_tokens=300,
            messages=[{"role": "user", "content": [{"type": "text", "text": "What color is this image?"},
                                                   {"type": "image_url", "image_url": {"url": img}}]}])
        tc = r.choices[0].message.tool_calls
        print(f"OK   {mid}: {time.perf_counter()-t0:.2f}s -> {tc[0].function.arguments if tc else 'no call'}")
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL {mid}: {time.perf_counter()-t0:.1f}s {str(exc)[:120]}")
