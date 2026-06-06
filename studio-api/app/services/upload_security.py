"""
Five-layer upload security service.

① File type whitelist (MIME + magic number dual verification)
② File size limits (image 10MB, video 500MB, audio 50MB, font 10MB)
③ Filename sanitization (path traversal, special chars)
④ Virus scan (ClamAV integration or async scan queue)
⑤ Storage isolation (project_id based directories)
"""

import os
import re
import struct
import hashlib
from typing import Tuple, Optional
from pathlib import Path


# --- Layer 1: MIME + Magic number whitelist ---

ALLOWED_TYPES = {
    "image": {
        "mime": {"image/jpeg", "image/png", "image/gif", "image/webp", "image/svg+xml"},
        "magic": {
            b"\xff\xd8\xff",           # JPEG
            b"\x89PNG\r\n\x1a\n",      # PNG
            b"GIF87a", b"GIF89a",      # GIF
            b"RIFF",                    # WEBP (RIFF....WEBP)
            b"<?xml", b"<svg",          # SVG
        },
        "max_size": 10 * 1024 * 1024,   # 10 MB
        "ext": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"},
    },
    "video": {
        "mime": {"video/mp4", "video/webm", "video/quicktime", "video/x-msvideo"},
        "magic": {
            b"\x00\x00\x00\x18ftypmp4",  # MP4 (various offsets)
            b"\x00\x00\x00\x20ftypmp4",
            b"\x1aE\xdf\xa3",             # WEBM / MKV (EBML)
            b"ftyp",                       # generic ftyp
            b"moov",                       # QuickTime
            b"RIFF",                       # AVI (RIFF....AVI )
        },
        "max_size": 500 * 1024 * 1024,  # 500 MB
        "ext": {".mp4", ".webm", ".mov", ".avi"},
    },
    "audio": {
        "mime": {"audio/mpeg", "audio/wav", "audio/ogg", "audio/aac", "audio/flac"},
        "magic": {
            b"ID3",                        # MP3
            b"\xff\xfb", b"\xff\xf3", b"\xff\xf2",  # MP3 frames
            b"RIFF",                       # WAV (RIFF....WAVE)
            b"OggS",                       # OGG
            b"\xff\xf1", b"\xff\xf9",      # AAC (ADTS)
            b"fLaC",                       # FLAC
        },
        "max_size": 50 * 1024 * 1024,   # 50 MB
        "ext": {".mp3", ".wav", ".ogg", ".aac", ".flac"},
    },
    "font": {
        "mime": {"font/ttf", "font/otf", "font/woff", "font/woff2", "application/x-font-ttf"},
        "magic": {
            b"\x00\x01\x00\x00",          # TTF
            b"OTTO",                       # OTF
            b"wOFF",                       # WOFF
            b"wOF2",                       # WOFF2
        },
        "max_size": 10 * 1024 * 1024,   # 10 MB
        "ext": {".ttf", ".otf", ".woff", ".woff2"},
    },
}


def _detect_file_type(content: bytes, declared_mime: str) -> Tuple[Optional[str], str]:
    """
    Detect file category from magic bytes and declared MIME.
    Returns (category, detected_mime_or_error).
    """
    # Try to match magic bytes
    detected_category = None
    for category, rules in ALLOWED_TYPES.items():
        for magic in rules["magic"]:
            if content.startswith(magic):
                detected_category = category
                break
            # Some formats have offset-based signatures
            if magic == b"ftyp" and b"ftyp" in content[:32]:
                detected_category = category
                break
            if magic == b"moov" and b"moov" in content[:32]:
                detected_category = category
                break
        if detected_category:
            break

    # SVG is text-based, check content
    if detected_category is None and (content.strip().startswith(b"<?xml") or content.strip().startswith(b"<svg")):
        detected_category = "image"

    # WEBP check: RIFF....WEBP
    if detected_category is None and content.startswith(b"RIFF") and b"WEBP" in content[:16]:
        detected_category = "image"

    # AVI check: RIFF....AVI
    if detected_category is None and content.startswith(b"RIFF") and b"AVI " in content[:16]:
        detected_category = "video"

    # WAV check: RIFF....WAVE
    if detected_category is None and content.startswith(b"RIFF") and b"WAVE" in content[:16]:
        detected_category = "audio"

    # MP4 check: any ftyp in first 64 bytes
    if detected_category is None and b"ftyp" in content[:64]:
        detected_category = "video"

    # Validate declared MIME against whitelist
    declared_category = None
    for category, rules in ALLOWED_TYPES.items():
        if declared_mime in rules["mime"]:
            declared_category = category
            break

    if declared_category is None:
        return None, f"MIME type '{declared_mime}' not in whitelist"

    if detected_category is None:
        return None, f"Could not verify file magic bytes for declared MIME '{declared_mime}'"

    if detected_category != declared_category:
        return None, f"MIME/category mismatch: declared {declared_category}, detected {detected_category}"

    return declared_category, declared_mime


def check_file_type(content: bytes, declared_mime: str) -> Tuple[str, str]:
    """
    Layer 1: MIME + magic number dual verification.
    Returns (category, mime_type) or raises ValueError.
    """
    category, msg = _detect_file_type(content, declared_mime)
    if category is None:
        raise ValueError(f"File type verification failed: {msg}")
    return category, msg


def check_file_size(category: str, size: int) -> None:
    """
    Layer 2: File size limit check.
    Raises ValueError if exceeded.
    """
    rules = ALLOWED_TYPES.get(category)
    if not rules:
        raise ValueError(f"Unknown file category: {category}")
    max_size = rules["max_size"]
    if size > max_size:
        raise ValueError(
            f"File size {size} bytes exceeds limit for {category}: {max_size} bytes"
        )


# --- Layer 3: Filename sanitization ---

_INVALID_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_PATH_TRAVERSAL = re.compile(r'\.{2,}[/\\]|^[/\\]')


def sanitize_filename(filename: str) -> str:
    """
    Layer 3: Sanitize filename to prevent path traversal and special chars.
    Returns a safe filename.
    """
    # Extract basename only
    name = os.path.basename(filename)
    # Remove invalid characters
    name = _INVALID_CHARS.sub("", name)
    # Remove path traversal patterns
    name = _PATH_TRAVERSAL.sub("", name)
    # Collapse multiple dots/spaces/slashes
    name = re.sub(r'\.+', '.', name)
    name = re.sub(r'\s+', ' ', name).strip()
    # Remove any remaining slashes (defense in depth)
    name = name.replace('/', '').replace('\\', '')
    # Ensure not empty
    if not name or name in {'.', '..', ''}:
        name = 'unnamed_file'
    return name


def get_safe_filename(original_name: str, category: str) -> str:
    """Generate a safe unique filename."""
    safe = sanitize_filename(original_name)
    # Ensure extension is valid for category
    _, ext = os.path.splitext(safe.lower())
    rules = ALLOWED_TYPES.get(category)
    if rules and ext not in rules["ext"]:
        # Remove any existing invalid extension first
        safe_base = safe
        if ext:
            safe_base = safe[: -len(ext)]
        # Pick first valid extension
        safe = safe_base + list(rules["ext"])[0]
    return safe


# --- Layer 4: Virus scan ---

async def scan_file(content: bytes) -> str:
    """
    Layer 4: Virus scan.
    Returns 'clean', 'infected', or 'pending' (if ClamAV unavailable).
    """
    try:
        import clamd
        cd = clamd.ClamdUnixSocket()
        result = cd.scan_stream(content)
        if result and "FOUND" in str(result):
            return "infected"
        return "clean"
    except Exception:
        # ClamAV not available: mark as pending for async queue
        return "pending"


# --- Layer 5: Storage isolation ---

def get_storage_path(project_id: int, category: str, safe_filename: str) -> str:
    """
    Layer 5: Build isolated storage path by project_id.
    Returns relative path like: projects/{project_id}/{category}/{safe_filename}
    """
    return f"projects/{project_id}/{category}/{safe_filename}"


# --- Utility: SHA-256 checksum ---

def compute_checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
