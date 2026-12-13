# Latency metrics

One input per step, run once (GTX 1650 4 GB, Ryzen CPU, Windows, 1920x1080 Paint screenshot). Single observations, not averages. Wall-clock seconds.

| Step | Seconds | Input | Result |
|---|---|---|---|
| YOLO, cold (includes model load) | 5.71 | 1920x1080, 8 tiles | ok |
| YOLO, warm | 0.19 | same image | ok |
| OCR (RapidOCR), cold (includes model load) | 5.29 | 1920x1080 | ok |
| OCR (RapidOCR), warm | 2.93 | same image | ok |
| Decision (`gemini:gemini-decision-1`) | 1.84 | 1 image, 3 options | ok |
| LLM (`groq:qwen/qwen3.8-27b`) | 1.03 | text only, one short prompt | ok |
| VLM (`groq:qwen/qwen3.8-27b`, no thinking) | **not measured** | 1 image (2 in the app) | HTTP 429, daily token limit; see below |

## VLM

The Groq free tier allows 200,000 tokens per day for this model. Earlier probing used it up (199,5xx used), so every image call now returns 429 until the limit resets. The numbers I have from earlier calls with the same settings:

- One image, no thinking, clean reply: **1.9 s** wall clock. Groq's own timing for a one-image call was 0.15 s, so the rest is network and request size. Prompt tokens were about 830 per image.
- The same call with thinking left on, or hitting a rate-limit wait: 17-21 s.

Each image is billed at about 2,048 tokens against the daily limit, so a scan-and-find step costs about 4,000 tokens of that limit (two images). Roughly 50 such steps use the day's allowance.

## What a scan-and-pick costs (from the table)

Warm YOLO + OCR is about 3.1 s, plus about 1.8 s for the decision call, so about 5 s without the VLM. The first scan of a session adds about 11 s of model loading.

## End to end: "Open Paint and draw a circle on the canvas" (14 Dec 2026)

One live run, 72.4 s wall clock, status `completed`. The screenshot afterwards shows one oval (399 x 292 px) on the canvas, so it is an ellipse, not a true circle. The Groq daily limit was used up, so the finder ran on the Gemini fallback.

| Level | Calls | Seconds | Input tokens | Output tokens |
|---|---|---|---|---|
| System 1A (decision, `gemini:gemini-decision-1`) | 10 | 24.4 | 76,686 | not reported |
| System 1B (finder, `gemini:gemini-3.5-flash-lite`) | 2 | 9.8 | 4,688 | 78 |
| System 0 (scan, actions) | 4 scans, 2 drags | 31.4 | none | none |

- Steps: 3 action choices, 4 box choices, 1 window choice, 4 scans, 2 vision finds, 2 drags, start and end gates.
- Scans: first 17.8 s (model loading), then about 4.3 s each (YOLO 0.5 s, OCR 3.5 s).
- Failed steps 0, human steps 0, fallbacks 0 (the decision model never failed; the LLM fallback itself is not counted in `fallbacks`, it shows as the model name).
- Cost: not estimated, the free-tier prices are unknown to the app.
- Not good: the first drag started in the toolbar; the second one drew the oval. Action choices sent about 18k input tokens each (about 180 options).

## Phase 4 live checks (13 Dec 2026)

| Run | Task | Status | Decision calls | Input tokens | Model s | Action s |
|---|---|---|---|---|---|---|
| `601d2a54...` | Open Paint, draw one circle | completed, 298 x 299 px circle | 9 (+2 finder) | 72,651 | 30.1 | 35.2 |
| `bb313726...` | 2 plus 3 in Calculator | completed | 9 | 43,328 | 23.1 | 8.6 |

The Paint run saved two `element_marked` images (steps 11 and 15); the Calculator run saved none (plain controls, no scan).
