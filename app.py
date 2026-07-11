import json
import os
import tempfile
import uuid
import threading
from datetime import datetime, timezone

import cv2
from flask import Flask, request, jsonify, send_from_directory, render_template

from video_processor import remove_watermark

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(tempfile.gettempdir(), "watermark_remover")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
OUTPUT_DIR = os.path.join(DATA_DIR, "outputs")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

GALLERY_INDEX = os.path.join(DATA_DIR, "gallery_index.json")

ALLOWED_EXT = {"mp4", "mov", "avi", "mkv", "webm"}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # 500 MB cap

# In-memory job tracking. Fine for a single-user local tool.
# video_id -> {progress, message, status, output, error,
#              original_name, uploaded_at, thumbnail, input_url, output_url, video_id}
JOBS = {}


def _save_gallery():
    entries = []
    for vid, job in JOBS.items():
        entries.append({"video_id": vid, **job})
    with open(GALLERY_INDEX, "w") as f:
        json.dump(entries, f, indent=2, default=str)


def _load_gallery():
    if os.path.exists(GALLERY_INDEX):
        with open(GALLERY_INDEX) as f:
            entries = json.load(f)
            for entry in entries:
                vid = entry["video_id"]
                JOBS[vid] = entry


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXT


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/upload", methods=["POST"])
def upload():
    if "video" not in request.files:
        return jsonify({"error": "No file was sent."}), 400

    file = request.files["video"]
    if file.filename == "" or not allowed_file(file.filename):
        return jsonify({"error": "Please upload a valid video file (mp4, mov, avi, mkv, webm)."}), 400

    video_id = uuid.uuid4().hex
    ext = file.filename.rsplit(".", 1)[1].lower()
    video_path = os.path.join(UPLOAD_DIR, f"{video_id}.{ext}")
    file.save(video_path)

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        cap.release()
        os.remove(video_path)
        return jsonify({"error": "Could not read that video file. Is it corrupted?"}), 400

    ok, frame = cap.read()
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()

    if not ok:
        os.remove(video_path)
        return jsonify({"error": "Could not extract a frame from that video."}), 400

    frame_filename = f"{video_id}_frame.jpg"
    cv2.imwrite(os.path.join(UPLOAD_DIR, frame_filename), frame)

    JOBS[video_id] = {
        "video_id": video_id,
        "original_name": file.filename,
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
        "status": "uploaded",
        "progress": 0.0,
        "message": "Uploaded",
        "thumbnail": f"/uploads/{frame_filename}",
        "input_url": f"/uploads/{video_id}.{ext}",
        "output_url": None,
        "error": None,
    }
    _save_gallery()

    return jsonify({
        "video_id": video_id,
        "video_ext": ext,
        "frame_url": f"/uploads/{frame_filename}",
        "width": width,
        "height": height,
    })


@app.route("/uploads/<path:filename>")
def serve_upload(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/process", methods=["POST"])
def process():
    data = request.get_json(force=True)
    video_id = data.get("video_id")
    video_ext = data.get("video_ext")
    box = data.get("box")

    if not video_id or not box:
        return jsonify({"error": "Missing video_id or box."}), 400

    input_path = os.path.join(UPLOAD_DIR, f"{video_id}.{video_ext}")
    if not os.path.exists(input_path):
        return jsonify({"error": "Uploaded video not found. Please upload again."}), 404

    output_path = os.path.join(OUTPUT_DIR, f"{video_id}_cleaned.mp4")

    job = JOBS.get(video_id)
    if not job:
        return jsonify({"error": "Job not found. Please upload again."}), 404

    job["status"] = "processing"
    job["progress"] = 0.0
    job["message"] = "Queued"

    def run_job():
        def progress_cb(frac, msg):
            JOBS[video_id]["progress"] = frac
            JOBS[video_id]["message"] = msg
        try:
            remove_watermark(input_path, output_path, box, progress_cb=progress_cb)
            JOBS[video_id]["status"] = "done"
            JOBS[video_id]["output"] = f"{video_id}_cleaned.mp4"
            JOBS[video_id]["output_url"] = f"/download/{video_id}"
            _save_gallery()
        except Exception as e:
            JOBS[video_id]["status"] = "error"
            JOBS[video_id]["error"] = str(e)
            _save_gallery()

    thread = threading.Thread(target=run_job, daemon=True)
    thread.start()

    return jsonify({"status": "started"})


@app.route("/progress/<video_id>")
def progress(video_id):
    job = JOBS.get(video_id)
    if not job:
        return jsonify({"error": "No such job."}), 404
    return jsonify(job)


@app.route("/download/<video_id>")
def download(video_id):
    job = JOBS.get(video_id)
    if not job or job.get("status") != "done":
        return jsonify({"error": "Not ready."}), 404
    return send_from_directory(OUTPUT_DIR, job["output"], as_attachment=True,
                                download_name="watermark_removed.mp4")


@app.route("/history")
def history():
    entries = sorted(JOBS.values(), key=lambda e: e.get("uploaded_at", ""), reverse=True)
    return jsonify(entries)


@app.route("/history/<video_id>", methods=["DELETE"])
def delete_history(video_id):
    job = JOBS.pop(video_id, None)
    if not job:
        return jsonify({"error": "Not found."}), 404
    if job.get("status") == "processing":
        return jsonify({"error": "Cannot delete while processing."}), 409

    for f in os.listdir(UPLOAD_DIR):
        if f.startswith(video_id):
            os.remove(os.path.join(UPLOAD_DIR, f))

    if job.get("output"):
        out_path = os.path.join(OUTPUT_DIR, job["output"])
        if os.path.exists(out_path):
            os.remove(out_path)

    _save_gallery()
    return jsonify({"ok": True})


if __name__ == "__main__":
    _load_gallery()
    app.run(debug=True, port=5000)
