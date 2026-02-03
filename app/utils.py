import base64
import mimetypes
from pathlib import Path

def guess_mime(path: str) -> str:
    mime, _ = mimetypes.guess_type(path)
    return mime or "application/octet-stream"

def file_to_data_url(path: str) -> str:
    p = Path(path)
    mime = guess_mime(str(p))
    b64 = base64.b64encode(p.read_bytes()).decode("utf-8")
    return f"data:{mime};base64,{b64}"

def is_http_url(s: str) -> bool:
    return s.startswith("http://") or s.startswith("https://")

def clamp_int(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, v))

def parse_size(size_str: str) -> tuple[int, int]:
    # expects "W*H"
    parts = (size_str or "").lower().split("*")
    if len(parts) != 2:
        raise ValueError("size 格式必须为 宽*高，例如 1536*1024")
    w = int(parts[0].strip())
    h = int(parts[1].strip())
    return w, h