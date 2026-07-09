"""GARI file walker — discovers indexable source files."""
from __future__ import annotations
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

SOURCE_EXTS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".java"}
OTHER_LANGS = {".cs": "C#", ".go": "Go",
               ".rs": "Rust", ".rb": "Ruby", ".php": "PHP", ".cpp": "C++",
               ".cc": "C++", ".c": "C", ".h": "C/C++", ".kt": "Kotlin",
               ".swift": "Swift", ".scala": "Scala", ".dart": "Dart"}
EXCLUDED_DIRS = {"node_modules", "dist", "build", ".next", ".git", "coverage",
                 "out", ".turbo", ".cache", "vendor", "__pycache__"}
MAX_FILE_BYTES = 1_000_000


@dataclass(frozen=True)
class SourceFile:
    path: str          # path relative to repo root, posix-style
    abs_path: str
    sha1: str
    mtime: float
    size: int


def _load_gitignore_dirs(root: Path) -> set[str]:
    """Cheap .gitignore support: honor bare directory-name lines."""
    extra: set[str] = set()
    gi = root / ".gitignore"
    if gi.is_file():
        for line in gi.read_text(errors="ignore").splitlines():
            line = line.strip().rstrip("/")
            if line and not line.startswith("#") and "/" not in line and "*" not in line:
                extra.add(line)
    return extra


def walk_repo(root: str | Path, lang_census: dict | None = None) -> list[SourceFile]:
    root = Path(root).resolve()
    excluded = EXCLUDED_DIRS | _load_gitignore_dirs(root)
    files: list[SourceFile] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in excluded and not d.startswith(".")]
        for fn in filenames:
            ext = os.path.splitext(fn)[1]
            if ext not in SOURCE_EXTS or fn.endswith(".d.ts"):
                if lang_census is not None and ext in OTHER_LANGS:
                    lang_census[OTHER_LANGS[ext]] = lang_census.get(OTHER_LANGS[ext], 0) + 1
                continue
            ap = Path(dirpath) / fn
            try:
                st = ap.stat()
            except OSError:
                continue
            if st.st_size > MAX_FILE_BYTES:
                continue
            data = ap.read_bytes()
            files.append(SourceFile(
                path=ap.relative_to(root).as_posix(),
                abs_path=str(ap),
                sha1=hashlib.sha1(data).hexdigest(),
                mtime=st.st_mtime,
                size=st.st_size,
            ))
    files.sort(key=lambda f: f.path)
    return files
