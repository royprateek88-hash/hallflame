"""List NVIDIA API models (Nemotron etc.) and probe which accept screenshots + tool calls."""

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

URL = "https://integrate.api.nvidia.com/v1"
client = openai.OpenAI(api_key=os.environ["NVIDIA_API_KEY"], base_url=URL, max_retries=0, timeout=40)
try:
    ids = sorted(m.id for m in client.models.list().data)
except Exception as exc:  # noqa: BLE001
    print("model list failed:", str(exc)[:300])
    sys.exit(1)
print(f"{len(ids)} models")
nem = [m for m in ids if "nemotron" in m.lower()]
vl = [m for m in ids if any(k in m.lower() for k in ("vl", "vision", "vlm"))]
print("nemotron:", ", ".join(nem))
print("vision-ish:", ", ".join(vl))

buf = io.BytesIO()
Image.new("RGB", (64, 32), (255, 0, 0)).save(buf, format="JPEG")
img = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
tool = [{"type": "function", "function": {"name": "report_color", "description": "Report the image's color.",
         "parameters": {"type": "object", "properties": {"color": {"type": "string"}}, "required": ["color"]}}}]

for m in [x for x in ids if x in set(nem) | set(vl)][:25]:
    t0 = time.perf_counter()
    try:
        r = client.chat.completions.create(
            model=m, tools=tool, tool_choice="required", max_tokens=300,
            messages=[{"role": "user", "content": [{"type": "text", "text": "What color is this image?"},
                                                   {"type": "image_url", "image_url": {"url": img}}]}])
        tc = r.choices[0].message.tool_calls
        print(f"VISION+TOOLS {m}: {time.perf_counter()-t0:.2f}s -> {tc[0].function.arguments if tc else 'no call'}")
    except Exception as exc:  # noqa: BLE001
        print(f"no           {m}: {time.perf_counter()-t0:.1f}s {str(exc)[:110]}")
