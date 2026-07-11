# Video Gallery / History — Implementation Plan

**Author:** Senior Engineer — 10+ yr full-stack, Python, media processing  
**Status:** Draft v1  
**Goal:** After upload or download, show the processed video inline + list all past uploads/processed videos in a gallery on the current page — no server reload, no separate page.

---

## 1. Problem Summary

Currently the app is purely stateless per session:

- Upload → mark box → process → one-time download link.
- Once you hit "Start over" or refresh, all state is gone.
- You cannot re-download a previously cleaned video unless you know its URL.
- There's no visual history of what was uploaded or what came out.

## 2. Desired Behaviour

### 2.1. After processing completes — show the result **inline** on the same page

This already works today (`#resultVideo` loads the processed video). But the video element should be **prominently displayed** with:

- The cleaned video auto-playing in a properly sized player
- A clear "Before / After" toggle (side-by-side or swipe) — stretch goal
- Download button right below

### 2.2. Gallery / History section

A new panel below or beside the current workflow showing:

| Column | Description |
|--------|-------------|
| Thumbnail | First-frame preview of the uploaded video |
| Filename | Original uploaded filename (or auto-generated name) |
| Status | Processed / Processing / Failed |
| Actions | Download cleaned video · View original · Delete |

This persists **for the duration of the server session** (in-memory or light DB).

### 2.3. Persistence model

Three tiers, in order of complexity:

#### Tier A — In-memory session list (MVP)
- The `JOBS` dict in `app.py` already tracks job state.
- Extend it to hold: `original_filename`, `thumbnail_url`, `created_at`, `download_url`.
- Return the full job history from a new `/history` endpoint.
- Lost on server restart — acceptable for a local tool.

#### Tier B — SQLite (recommended for 1 session)
- Add a `videos` table: `id, original_name, status, created_at, thumbnail_path, input_path, output_path`.
- Survives server restart; allows listing, deletion, re-download.
- Zero infrastructure — Python `sqlite3` is built-in.

#### Tier C — File-system index (simplest, no DB)
- On upload, write a JSON index file (`gallery_index.json`) next to the outputs.
- On restart, `app.py` reads the index back into memory.
- Easy to inspect, no migration, no DB dependency.

**Recommendation: Tier C for this project.** Minimal code, survives restarts, no new dependency.

### 2.4. Data stored per entry

```
{
  "id": "abc123",
  "original_name": "my_video.mp4",
  "uploaded_at": "2026-07-11T10:00:00Z",
  "status": "done" | "processing" | "error",
  "thumbnail": "/uploads/abc123_frame.jpg",
  "input_url": "/uploads/abc123.mp4",
  "output_url": "/download/abc123",
  "error": null
}
```

## 3. Implementation Steps

### Step 1 — Backend: Add `/history` endpoint

In `app.py`:

- Rename `JOBS` → a richer structure that stores `original_name`, `timestamp`, `thumbnail`.
- Add route `GET /history` → returns JSON array of all entries (latest first).
- Add route `DELETE /history/<video_id>` → remove entry and clean up files.
- On upload (`/upload`), store `original_name` and `thumbnail` into `JOBS`.
- On process completion, update `status` to `done` and set `output_url`.

Optionally write `gallery_index.json` after each mutation (Tier C persistence).

### Step 2 — Backend: Add `/gallery` data file

Write a small helper:

```python
GALLERY_INDEX = os.path.join(BASE_DIR, "gallery_index.json")

def _save_gallery():
    with open(GALLERY_INDEX, "w") as f:
        json.dump(list(JOBS.values()), f)

def _load_gallery():
    if os.path.exists(GALLERY_INDEX):
        with open(GALLERY_INDEX) as f:
            return json.load(f)
    return []
```

Call `_save_gallery()` after every state mutation.

### Step 3 — Frontend: Add gallery UI

In `index.html`, add a new panel **below the main workflow** (or collapsible):

```
<section class="panel" id="panel-history">
  <h2>History</h2>
  <div id="historyList">
    <!-- rendered by JS -->
  </div>
</section>
```

Each card shows:

- Thumbnail  
- Original filename  
- Status badge  
- "Download" / "View original" / "Delete" buttons  

Hide the section when empty. Add a "Refresh" button.

### Step 4 — Frontend: Fetch and render history on page load

In `script.js`:

- On page load, `fetch('/history')` → populate `#historyList`.
- After processing completes, re-fetch history (or optimistically push the new entry).
- Delete button → `DELETE /history/<id>` → remove card from DOM.

### Step 5 — Frontend: Allow re-download / re-view

- Clicking a history card's "Download" triggers the same download flow.
- Clicking "View original" loads the original video in a video player overlay or inline preview.
- This reuses the existing `/download/<video_id>` and `/uploads/<filename>` URLs.

### Step 6 — Cleanup stale files (optional but good practice)

- Add a TTL or manual "Clear all" button.
- Add a background GC that removes entries older than N days (only if Tier C or B).

## 4. Data Flow Diagram (text)

```
Browser                         Flask Server
-------                         ------------
   |                                |
   |--- POST /upload (file) ------->|-- save file
   |<--- { video_id, frame_url } ---|-- update gallery
   |                                |
   |--- POST /process ------------->|-- start thread
   |<--- { status: started } -------|
   |                                |
   |--- GET /progress/:id -------->|-- return progress
   |<--- { progress, status } ------|
   |                                |
   |--- GET /download/:id --------->|-- send file
   |<--- (binary video) ------------|
   |                                |
   |--- GET /history -------------->|-- read gallery_index.json
   |<--- [{ entry }, ...] ----------|
   |                                |
   |--- DELETE /history/:id ------->|-- remove files + index entry
   |<--- { ok } --------------------|
```

## 5. Risks & Mitigations

| Risk | Mitigation |
|------|-----------|
| Disk fills with old uploads | Add "Clear history" button + optional max-entry cap (e.g. 20) |
| Gallery gets slow with 100s of entries | Paginate at 20 per page; lazy-load thumbnails |
| File deletion races with active download | Only allow delete if status != "processing" |
| User refreshes — in-memory state lost | Tier C file index solves this |
| Large video thumbnails bloat the page | Use small JPEG (320 px wide) on upload, not full-res frame |

## 6. Effort Estimate

| Area | Estimated time |
|------|---------------|
| Backend: `/history` + `/history/<id>` routes | ~30 min |
| Backend: Gallery index file (Tier C persistence) | ~15 min |
| Frontend: History panel HTML + CSS | ~20 min |
| Frontend: History render + CRUD in JS | ~30 min |
| Testing + edge cases | ~20 min |
| **Total** | **~2 hours** |

A single engineer familiar with the codebase can ship this in one sitting.

## 7. Future Iterations (not in scope for v1)

- **Before / After slider** — drag a handle to reveal the watermark vs. cleaned region
- **Side-by-side comparison** — two video players synced
- **Batch processing** — upload multiple videos, process queue
- **Progress persistence** — survive browser refresh during processing
- **Drag-to-reorder** history by drag-and-drop
- **Export all** — zip download of all cleaned videos
