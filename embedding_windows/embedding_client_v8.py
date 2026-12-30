"""Gemini embedding protocol shared by the offline indexer and the future server."""
import json
import math
import re
import urllib.error
import urllib.request

MODEL = "gemini-embedding-2"
DIM = 768
# Changes to the model OR document formatting require a new index identifier.
INDEX_MODEL = MODEL + ":768:rr-v1"
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/" + MODEL + ":embedContent"

class EmbeddingError(Exception):
    pass

def payload(text, *, title=None):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty embedding content")
    if title is None:
        prompt = "task: search result | query: " + text[:5500]
    else:
        prompt = "title: " + " ".join(title.split())[:140] + " | text: " + text[:5500]
    return {"model": "models/" + MODEL, "content": {"parts": [{"text": prompt}]},
            "outputDimensionality": DIM}

def vector_literal(values):
    if not isinstance(values, list) or len(values) != DIM or not all(
        type(x) in (int, float) and math.isfinite(x) for x in values
    ):
        raise ValueError("Invalid embedding vector")
    norm = math.hypot(*values)
    if not math.isfinite(norm) or norm < 1e-12:
        raise ValueError("Invalid embedding norm")
    return "[" + ",".join(format(x/norm, ".9g") for x in values) + "]"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def normalize_api_key(value):
    # Authorization keys introduced in 2026 use the AQ. prefix. Do not
    # assume the legacy AIza-only character set; never send another service's URL.
    value=value.strip()
    if len(value)>=2 and value[0] in ("'",'"') and value[-1]==value[0]:
        value=value[1:-1].strip()
    if not re.fullmatch(r"(?:AIza|AQ\.)[A-Za-z0-9_.~+/=-]{16,509}", value):
        raise ValueError("Копіюйте повний ключ Gemini (AIza або AQ.), не адресу Neon.")
    return value

def verify_api_key(api_key):
    # Read model metadata only; no generation or embedding charge.
    key=normalize_api_key(api_key)
    req=urllib.request.Request(ENDPOINT.removesuffix(":embedContent"),
        headers={"x-goog-api-key":key},method="GET")
    opener=urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(req,timeout=25) as resp:
            result=json.loads(resp.read(250000))
        if result.get("name")!="models/"+MODEL:
            raise EmbeddingError("Gemini model metadata mismatch")
        if "embedContent" not in result.get("supportedGenerationMethods",[]):
            raise EmbeddingError("Gemini model does not report embedContent")
    except urllib.error.HTTPError as e:
        raise EmbeddingError("Gemini HTTP "+str(e.code)) from None
    except (urllib.error.URLError,TimeoutError,OSError):
        raise EmbeddingError("Gemini network error") from None
    except (ValueError,TypeError):
        raise EmbeddingError("Gemini invalid model metadata") from None
    return key

def embed(api_key, text, *, title=None):
    req = urllib.request.Request(ENDPOINT, data=json.dumps(payload(text, title=title), ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key}, method="POST")
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(req, timeout=40) as resp:
            obj = json.loads(resp.read(2000000))
        return vector_literal(obj["embedding"]["values"])
    except urllib.error.HTTPError as e:
        # Never print response body, request headers or secrets; quota stops the run.
        raise EmbeddingError("Gemini HTTP " + str(e.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise EmbeddingError("Gemini network error") from None
    except (ValueError, KeyError, TypeError):
        raise EmbeddingError("Gemini returned invalid embedding") from None
