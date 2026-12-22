"""Build a clean, privacy-safe portable ZIP of ThreadShort Studio ready to share."""
from __future__ import annotations

import py_compile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RELEASE_DIR = ROOT / "release"
ZIP_PATH = RELEASE_DIR / "ThreadShort_Studio_Portable.zip"
TOP_FOLDER = "ThreadShort_Studio"

ROOT_FILES = [
    "run.py",
    "requirements.txt",
    "CAI_DAT_LAN_DAU.bat",
    "MO_STUDIO.bat",
    "HUONG_DAN_SU_DUNG.txt",
]

INCLUDE_DIRS = [
    "app",
    "web",
    "assets",
    "scripts",
]

INCLUDE_DATA_FILES = [
    "data/abbreviations.json",
    "data/euphemisms.json",
]

FORBIDDEN_SUBSTRS = (
    "chrome_profile",
    "settings.json",
    "studio.db",
    "tts_cache",
    "ocr_cache",
    "ocr_models",
    "vision_models",
    "assets/logos/",
    "data/work",
    ".venv",
    "__pycache__",
    "desktop_app.log",
    ".env",
)


def _should_skip(rel_posix: str) -> bool:
    low = rel_posix.lower()
    if "__pycache__" in low or low.endswith((".pyc", ".pyo", ".log")):
        return True
    return any(bad in low for bad in FORBIDDEN_SUBSTRS)


def build_zip() -> Path:
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()

    added_files: list[str] = []

    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # Root files
        for fname in ROOT_FILES:
            fpath = ROOT / fname
            if not fpath.exists():
                raise FileNotFoundError(f"Missing required root file: {fpath}")
            arc = f"{TOP_FOLDER}/{fname}"
            zf.write(fpath, arc)
            added_files.append(arc)

        # Code & asset directories
        for dname in INCLUDE_DIRS:
            dpath = ROOT / dname
            if not dpath.exists():
                continue
            for fpath in sorted(dpath.rglob("*")):
                if not fpath.is_file():
                    continue
                rel = fpath.relative_to(ROOT).as_posix()
                if _should_skip(rel):
                    continue
                if fpath.suffix == ".py":
                    py_compile.compile(str(fpath), doraise=True)
                arc = f"{TOP_FOLDER}/{rel}"
                # Store already-compressed video/audio faster with ZIP_STORED; compress text/code
                comp = zipfile.ZIP_STORED if fpath.suffix.lower() in (".mp4", ".mp3", ".jpg", ".jpeg", ".png", ".webp") else zipfile.ZIP_DEFLATED
                zf.write(fpath, arc, compress_type=comp)
                added_files.append(arc)

        # Clean default dictionaries only (zero personal data)
        for rel in INCLUDE_DATA_FILES:
            fpath = ROOT / rel
            if fpath.exists():
                arc = f"{TOP_FOLDER}/{rel}"
                zf.write(fpath, arc)
                added_files.append(arc)

        # Create clean empty placeholder directories so recipient sees output/ and bin/ immediately
        for empty_dir in ("output", "bin"):
            zf.writestr(f"{TOP_FOLDER}/{empty_dir}/README.txt", f"Thu muc {empty_dir} cua ThreadShort Studio.\n")
            added_files.append(f"{TOP_FOLDER}/{empty_dir}/README.txt")

    # Strict audit of the produced ZIP
    with zipfile.ZipFile(ZIP_PATH, "r") as zf:
        names = zf.namelist()
        bad_hits = [n for n in names if any(b in n.lower() for b in FORBIDDEN_SUBSTRS)]
        if bad_hits:
            raise RuntimeError(f"SECURITY AUDIT FAILED! Private files found in ZIP: {bad_hits[:5]}")
        bad_mp4s = [n for n in names if n.lower().endswith(".mp4") and "/assets/" not in n.lower()]
        if bad_mp4s:
            raise RuntimeError(f"Unexpected non-asset MP4 in ZIP: {bad_mp4s}")
        required = [
            f"{TOP_FOLDER}/CAI_DAT_LAN_DAU.bat",
            f"{TOP_FOLDER}/MO_STUDIO.bat",
            f"{TOP_FOLDER}/HUONG_DAN_SU_DUNG.txt",
            f"{TOP_FOLDER}/run.py",
            f"{TOP_FOLDER}/requirements.txt",
            f"{TOP_FOLDER}/app/main.py",
            f"{TOP_FOLDER}/web/index.html",
            f"{TOP_FOLDER}/assets/memes/catalog.json",
            f"{TOP_FOLDER}/data/abbreviations.json",
            f"{TOP_FOLDER}/data/euphemisms.json",
        ]
        missing = [r for r in required if r not in names]
        if missing:
            raise RuntimeError(f"Missing required files in ZIP: {missing}")

    size_mb = ZIP_PATH.stat().st_size / (1024 * 1024)
    print(f"BUILT: {ZIP_PATH} ({size_mb:.2f} MB, {len(added_files)} files)")
    print("PRIVACY_AND_INTEGRITY_AUDIT_PASSED")
    return ZIP_PATH


if __name__ == "__main__":
    build_zip()
