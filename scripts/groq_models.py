"""List the Groq models this key can use, and probe which accept images + tool calls."""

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

client = openai.OpenAI(api_key=os.environ["GROQ_API_KEY"], base_url="https://api.groq.com/openai/v1")
models = sorted(m.id for m in client.models.list().data)
print("models:", ", ".join(models))

buf = io.BytesIO()
Image.new("RGB", (64, 32), (255, 0, 0)).save(buf, format="JPEG")
img = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
tool = [{"type": "function", "function": {"name": "report_color", "description": "Report the image's color.",
         "parameters": {"type": "object", "properties": {"color": {"type": "string"}}, "required": ["color"]}}}]

skip = ("whisper", "tts", "guard", "playai", "orpheus", "distil", "compound", "allam")
for m in models:
    if any(s in m.lower() for s in skip):
        continue
    t0 = time.perf_counter()
    try:
        r = client.chat.completions.create(
            model=m, tools=tool, tool_choice="required", max_tokens=200,
            messages=[{"role": "user", "content": [{"type": "text", "text": "What color is this image?"},
                                                   {"type": "image_url", "image_url": {"url": img}}]}])
        tc = r.choices[0].message.tool_calls
        print(f"VISION+TOOLS {m}: {time.perf_counter()-t0:.2f}s -> {tc[0].function.arguments if tc else 'no call'}")
    except Exception as exc:  # noqa: BLE001
        print(f"no           {m}: {str(exc)[:90]}")
