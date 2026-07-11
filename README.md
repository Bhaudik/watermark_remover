# Watermark Remover (local web app)

Removes a fixed-position watermark/logo from a video: you mark the region
once, and it's traced out of every frame.

## How it works (short version)

1. All frames + audio are extracted from your video.
2. For each frame, nearby frames are checked with optical flow to see if the
   background behind the watermark shows through there instead (this works
   because the camera/background usually shifts slightly over time, even if
   the watermark itself never moves).
3. Wherever no neighboring frame reveals the true background, classic
   single-frame inpainting fills the gap instead.
4. Frames are re-assembled into a video and the original audio is re-attached.

Quality depends on what's behind the watermark: plain/slowly-changing
backgrounds clean up very well; a watermark sitting over fast, complex motion
(e.g. a moving face) will look softer in that patch.

**Before using this:** many AI video tools (Gemini/Veo, etc.) add this
watermark deliberately to mark content as AI-generated, per their own terms
of use. Removing it may go against those terms — worth checking if this
video will be published or shared publicly.

## Setup

You need Python 3.9+ and `ffmpeg` installed on your machine.

```bash
# check ffmpeg is installed
ffmpeg -version

# install Python dependencies
pip install -r requirements.txt
```

## Run

```bash
python app.py
```

Then open **http://127.0.0.1:5000** in your browser.

## Using it

1. Upload your video.
2. Drag a box over the watermark on the first frame shown (make it a little
   bigger than the logo itself — a tight box leaves a thin ring behind).
3. Click "Remove watermark" and wait — this runs on your CPU, so longer or
   higher-resolution clips take more time.
4. Preview and download the cleaned video.

## Notes / limits

- This assumes the watermark stays in the exact same position for the whole
  video (as you confirmed for your case). If it moves or changes size, this
  approach won't work as-is.
- Everything runs locally — nothing is uploaded anywhere external.
- For very long videos, all frames are held in memory during processing; if
  you hit memory issues on a long/high-res clip, trim the video first.
