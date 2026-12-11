"""
One Take Studio - web server.
Run:  python server.py   then open http://localhost:8000
"""

import shutil
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

import engine

ROOT = Path(__file__).parent
JOBS = ROOT / "jobs"
JOBS.mkdir(exist_ok=True)
MAX_BYTES = 200 * 1024 * 1024  # 200 MB per file

app = FastAPI(title="One Take Studio")


def _save_upload(up: UploadFile, dest_dir: Path, name: str) -> Path:
    suffix = Path(up.filename or "").suffix.lower()[:8] or ".bin"
    dest = dest_dir / f"{name}{suffix}"
    with dest.open("wb") as f:
        shutil.copyfileobj(up.file, f)
    if dest.stat().st_size > MAX_BYTES:
        raise HTTPException(413, "File is too big (200 MB max).")
    if dest.stat().st_size == 0:
        raise HTTPException(400, f"The {name} file is empty.")
    return dest


@app.get("/")
def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/options")
def options():
    return {
        "styles": {k: v["label"] for k, v in engine.STYLES.items()},
        "loudness": {k: v[1] for k, v in engine.LOUDNESS_TARGETS.items()},
    }


# A plain "def" (not async) so FastAPI runs the heavy audio work in a
# background thread and the site stays responsive.
@app.post("/api/process")
def process(
    vocal: UploadFile = File(...),
    beat: UploadFile | None = File(None),
    style: str = Form("clean"),
    loudness: str = Form("streaming"),
    offset_ms: float = Form(0.0),
):
    if style not in engine.STYLES:
        raise HTTPException(400, "Unknown style.")
    if loudness not in engine.LOUDNESS_TARGETS:
        raise HTTPException(400, "Unknown loudness option.")
    if not -2000 <= offset_ms <= 2000:
        raise HTTPException(400, "Timing nudge must be between -2000 and 2000 ms.")

    job_id = uuid.uuid4().hex[:12]
    job_dir = JOBS / job_id
    (job_dir / "in").mkdir(parents=True)
    vocal_path = _save_upload(vocal, job_dir / "in", "vocal")
    beat_path = _save_upload(beat, job_dir / "in", "beat") if beat and beat.filename else None

    try:
        result = engine.process(vocal_path, job_dir / "out", beat_path,
                                style, loudness, offset_ms)
    except Exception as e:  # bad/corrupt file etc.
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(422, f"Couldn't process that audio: {e}")
    result["job"] = job_id
    return result


@app.get("/api/file/{job_id}/{name}")
def get_file(job_id: str, name: str, download: bool = False):
    if not job_id.isalnum() or "/" in name or ".." in name:
        raise HTTPException(400, "Bad path.")
    path = JOBS / job_id / "out" / name
    if not path.is_file():
        raise HTTPException(404, "Not found.")
    nice = f"one-take-{name}" if download else None
    return FileResponse(path, filename=nice)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
