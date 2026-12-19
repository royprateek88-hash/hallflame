"""Probe NVIDIA models: text-only tool calling speed, vision retry, and rate-limit headers."""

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

client = openai.OpenAI(api_key=os.environ["NVIDIA_API_KEY"], base_url="https://integrate.api.nvidia.com/v1",
                       max_retries=0, timeout=60)
tool = [{"type": "function", "function": {
    "name": "click", "description": "Click an element by id.",
    "parameters": {"type": "object", "properties": {"element_id": {"type": "integer"}}, "required": ["element_id"]}}}]
screen = ('Window: Test form\nKeyboard focus: Edit "Name" (text field)\n[1] Edit "Name"\n[2] Button "Cancel"\n'
          '[3] Button "Save"\nTASK: click the Save button.')

for model in ("nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3-ultra-550b-a55b",
              "nvidia/nemotron-3.5-bolt-e4b"):
    for attempt in range(2):
        t0 = time.perf_counter()
        try:
            r = client.chat.completions.with_raw_response.create(
                model=model, tools=tool, tool_choice="required", max_tokens=400,
                messages=[{"role": "user", "content": screen}])
            msg = r.parse().choices[0].message
            tc = msg.tool_calls
            limits = {k: v for k, v in r.headers.items() if "ratelimit" in k.lower()}
            print(f"TEXT {model}: {time.perf_counter()-t0:.2f}s -> "
                  f"{(tc[0].function.name + tc[0].function.arguments) if tc else 'no call: ' + str(msg.content)[:80]}"
                  f" {limits or ''}")
        except Exception as exc:  # noqa: BLE001
            print(f"TEXT {model}: {time.perf_counter()-t0:.1f}s ERROR {str(exc)[:120]}")

buf = io.BytesIO()
Image.new("RGB", (64, 32), (255, 0, 0)).save(buf, format="JPEG")
img = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
color = [{"type": "function", "function": {"name": "report_color", "description": "Report the image color.",
          "parameters": {"type": "object", "properties": {"color": {"type": "string"}}, "required": ["color"]}}}]
for attempt in range(4):
    t0 = time.perf_counter()
    try:
        r = client.chat.completions.create(
            model="nvidia/nemotron-3.5-super-vl-120b-a12b", tools=color, tool_choice="required", max_tokens=400,
            messages=[{"role": "user", "content": [{"type": "text", "text": "What color is this image?"},
                                                   {"type": "image_url", "image_url": {"url": img}}]}])
        tc = r.choices[0].message.tool_calls
        print(f"VISION super-vl: {time.perf_counter()-t0:.2f}s -> {tc[0].function.arguments if tc else 'no call'}")
        break
    except Exception as exc:  # noqa: BLE001
        print(f"VISION super-vl attempt {attempt + 1}: {str(exc)[:110]}")
        time.sleep(5)
