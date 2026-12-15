LOCAL AI MODELS (Gemma 4 & Custom GGUFs)
========================================

EASIEST WAY — 1-CLICK IN-GAME DOWNLOAD
--------------------------------------
Launch Project Sovereign, open Settings -> Model -> On this computer, and click
Download next to the model that matches your graphics card (downloads directly
from Hugging Face with pause/resume):

  - Fast  (E4B, ~4 GB)   — best for 8 GB VRAM cards; quickest download/replies.
  - Full  (26B, ~14 GB)  — recommended for 12–24 GB VRAM cards; best writing.
  - Ultra (31B, ~16 GB)  — optional dense model for 32 GB-class GPUs
                           (RTX 5090 / RTX 6000 Ada, 24+ GB free VRAM).

MANUAL / OFFLINE INSTALL
------------------------
If you prefer downloading models manually and dropping them into this folder
(backend\models\), use these exact filenames from Hugging Face (unsloth):

  Fast  (E4B):  gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf
                mtp-gemma-4-E4B-it.gguf                 (optional drafter)
  Full  (26B):  gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf
                mtp-gemma-4-26B-A4B-it.gguf             (optional drafter)
  Ultra (31B):  gemma-4-31B-it-qat-UD-Q4_K_XL.gguf

ADVANCED: CUSTOM .GGUF MODELS
-----------------------------
You may also place another .gguf file in this folder (or reference one anywhere
on disk) via Settings -> Model -> On this computer -> Advanced: Custom local
model (.gguf). This is experimental: Sovereign is tuned for Gemma 4 with 24k
context and structured JSON grammar, so other models may break formatting or
require different VRAM.
