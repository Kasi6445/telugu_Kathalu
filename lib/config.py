import json
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR    = Path(__file__).parent.parent
STORIES_DIR = BASE_DIR / "stories"
INDEX_FILE  = STORIES_DIR / "index.json"
DRAFTS_DIR  = BASE_DIR / "drafts"
LOGS_DIR    = BASE_DIR / "logs"

GEMINI_API_KEY  = os.getenv("GEMINI_API_KEY")
GCP_PROJECT_ID  = os.getenv("GCP_PROJECT_ID")
GCP_LOCATION    = os.getenv("GCP_LOCATION", "us-central1")
# Explicit opt-in required to allow AI Studio path when GCP_PROJECT_ID is absent.
# Set ALLOW_AI_STUDIO=true ONLY for local dev/testing without a GCP project.
# Never set this to true in a production environment with GCP_PROJECT_ID available.
ALLOW_AI_STUDIO = os.getenv("ALLOW_AI_STUDIO", "false").lower() == "true"


# ── AI kill switch ────────────────────────────────────────────────────────────
# Every paid AI call (Gemini text, Gemini TTS, Gemini/Imagen images, Cloud TTS)
# is refused unless AI_ENABLED=true is set in the environment or .env.
# Default is OFF so a stray commit, workflow run or script can never spend money.
class AIGuardError(BaseException):
    """Base for spend guards. Subclasses BaseException on purpose, so the many
    `except Exception:` retry/fallback blocks in the pipeline cannot swallow it
    and quietly try another paid model instead."""


class AIDisabledError(AIGuardError):
    """Raised when code tries to call a paid AI API while AI_ENABLED is not true."""


def ai_enabled() -> bool:
    return os.getenv("AI_ENABLED", "false").strip().lower() == "true"


def require_ai_enabled(what: str = "AI call") -> None:
    """Raise AIDisabledError unless AI_ENABLED=true. Call before any paid API client."""
    if not ai_enabled():
        raise AIDisabledError(
            f"[AI OFF] Refusing {what}: AI_ENABLED is not 'true'. "
            "Set AI_ENABLED=true in .env (local) or the AI_ENABLED repository "
            "variable (GitHub Actions) only when you have credits and want to spend them."
        )

# ── Startup routing log — prints once at import time ──────────────────────────
if GCP_PROJECT_ID:
    print(
        f"[CONFIG] Routing: Vertex AI | project={GCP_PROJECT_ID} | location={GCP_LOCATION}"
        f" | ALLOW_AI_STUDIO={ALLOW_AI_STUDIO}",
        flush=True,
    )
elif ALLOW_AI_STUDIO:
    print("[CONFIG] Routing: AI Studio API key | ALLOW_AI_STUDIO=true", flush=True)
else:
    print(
        "[CONFIG] WARNING: GCP_PROJECT_ID not set and ALLOW_AI_STUDIO!=true — "
        "make_client() will raise RuntimeError on first call",
        flush=True,
    )


def make_client():
    """Return a Gemini client routed to Vertex AI when GCP_PROJECT_ID is set.

    Guards, in order:
      1. AI kill switch: raises AIDisabledError unless AI_ENABLED=true.
      2. If GCP_PROJECT_ID is absent and ALLOW_AI_STUDIO is not 'true', raises
         RuntimeError instead of silently billing AI Studio.

    The client is always wrapped in CostTrackedClient, which logs every call to
    logs/cost_audit.jsonl and enforces the per-run call and spend budget
    (AI_MAX_CALLS_PER_RUN, AI_MAX_USD_PER_RUN). If the wrapper cannot be loaded
    we refuse to return an unguarded client.
    """
    require_ai_enabled("Gemini client")
    from google import genai

    if GCP_PROJECT_ID:
        client = genai.Client(vertexai=True, project=GCP_PROJECT_ID, location=GCP_LOCATION)
    else:
        if not ALLOW_AI_STUDIO:
            raise RuntimeError(
                "[CONFIG] Refusing to create AI Studio client: GCP_PROJECT_ID is not set "
                "and ALLOW_AI_STUDIO is not 'true'.\n"
                "  Fix 1 (recommended): set GCP_PROJECT_ID in .env to route via Vertex AI\n"
                "  Fix 2 (dev/testing): set ALLOW_AI_STUDIO=true in .env to allow AI Studio explicitly"
            )
        client = genai.Client(api_key=GEMINI_API_KEY)

    from lib.cost_tracker import CostTrackedClient
    return CostTrackedClient(client)

BASE_URL = "https://www.telugukathalu.in"

STYLE_LOCK = (
    "Hand-painted children's storybook illustration, classic Indian Chandamama and Amar Chitra Katha style. "
    "DETAIL LEVEL: highly detailed backgrounds — trees with individual leaves, rocks with texture, "
    "flowing water with ripples, ground with soil grain. Visible pencil linework under soft watercolor washes. "
    "Rich environmental storytelling — every background element is carefully rendered, not flat or sparse. "
    "Expressive character faces with clear emotions. Warm earth-tone palette (terracotta, cream, sage green, warm ochre). "
    "Clean composition with breathing space. "
    "NOT photorealistic. NOT 3D render. NOT anime. NOT flat modern cartoon. NOT simple clip art. NOT dark or gritty. "
    "NO cracked earth, NO apocalyptic atmosphere, NO aggressive poses, "
    "NO spread wings unless scene is explicitly about flying, NO menacing expressions. "
    "Characters should look gentle, friendly, and age-appropriate for children 5-10."
)


def load_categories() -> dict:
    path = BASE_DIR / "categories.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_categories(categories: dict):
    path = BASE_DIR / "categories.json"
    tmp  = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(categories, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def load_index() -> dict:
    if INDEX_FILE.exists():
        with open(INDEX_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"stories": []}
