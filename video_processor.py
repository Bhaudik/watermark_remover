"""
video_processor.py

Removes a fixed-position watermark/logo from a video.

Because the watermark sits in the exact same pixel box in every frame,
no single frame ever shows the true background there directly underneath
it. So we can't just "copy pixel (x,y) from another frame" - that spot is
covered in every frame too.

Instead we use a flow-guided temporal approach:
  1. For each frame, look at a handful of neighboring frames (before/after).
  2. Estimate optical flow (pixel motion) between the current frame and each
     neighbor.
  3. Use that flow to figure out, for every pixel inside the watermark box,
     where that same piece of background *moved to* in the neighboring frame.
     If the background/camera shifts even slightly over time, that piece of
     background will have moved out from under the watermark in some nearby
     frame, revealing its real color there.
  4. Warp the neighbor frame according to the flow so those revealed pixels
     land back in the right spot, and collect these candidate values.
  5. Take the median across all valid candidates for each pixel (median is
     robust to occasional bad flow estimates).
  6. Any pixels that still have no valid candidate (e.g. static background
     with literally zero motion) are filled with classic single-frame
     spatial inpainting (OpenCV Telea) as a fallback.
  7. Blend the result back into the frame with a softly feathered mask edge
     so there's no visible seam.

This is a lightweight, dependency-free (no big model download) approximation
of proper "flow-guided" video inpainting.
"""

import os
import subprocess
import cv2
import numpy as np


def _ffmpeg_path():
    """Return path to ffmpeg executable (bundled via imageio-ffmpeg if available)."""
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except ImportError:
        return "ffmpeg"


def _feathered_mask(mask, feather=15):
    """Return a float32 [0,1] mask with soft (feathered) edges for blending."""
    mask_f = mask.astype(np.float32) / 255.0
    blurred = cv2.GaussianBlur(mask_f, (0, 0), sigmaX=feather, sigmaY=feather)
    # Keep the core fully opaque, only the edges are soft.
    combined = np.clip(mask_f + blurred, 0, 1)
    return combined


def _dilate_mask(mask, pixels=6):
    kernel = np.ones((pixels, pixels), np.uint8)
    return cv2.dilate(mask, kernel, iterations=1)


def _ffmpeg_available():
    """Check if ffmpeg (bundled or system) is usable."""
    ffmpeg = _ffmpeg_path()
    try:
        result = subprocess.run(
            [ffmpeg, "-version"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=10,
        )
        return result.returncode == 0
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return False


def _extract_audio(input_path, audio_path):
    """Pull the audio track out to a temp file. Returns False if no audio."""
    ffmpeg = _ffmpeg_path()
    try:
        cmd = [
            ffmpeg, "-y", "-i", input_path,
            "-vn", "-acodec", "copy", audio_path,
        ]
        result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=300)
        return result.returncode == 0 and os.path.exists(audio_path) and os.path.getsize(audio_path) > 0
    except Exception:
        return False


def _mux_audio(video_only_path, audio_path, final_path, has_audio):
    ffmpeg = _ffmpeg_path()
    if has_audio:
        cmd = [
            ffmpeg, "-y",
            "-i", video_only_path,
            "-i", audio_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-preset", "medium",
            "-c:a", "aac",
            "-map", "0:v:0", "-map", "1:a:0",
            "-shortest",
            final_path,
        ]
    else:
        cmd = [
            ffmpeg, "-y", "-i", video_only_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-preset", "medium",
            final_path,
        ]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=600)
    except Exception:
        return False
    return True


def remove_watermark(input_path, output_path, box, progress_cb=None,
                      neighbor_offsets=(-6, -3, 3, 6), crop_pad=120):
    """
    box: dict with x, y, w, h in the ORIGINAL video's pixel coordinates.
    progress_cb: optional callable(fraction_done: float, message: str)

    Speed note: optical flow is only computed on a small crop around the
    watermark box (padded by `crop_pad` px) instead of the whole frame, and
    uses OpenCV's DIS algorithm (fast preset) instead of Farneback. Since the
    watermark box is usually tiny relative to the full frame, this is the
    difference between "flow over the whole 1920x1080 image" and "flow over
    a few hundred pixels" - which is where almost all the runtime was going.
    """
    def report(frac, msg):
        if progress_cb:
            progress_cb(frac, msg)

    ffmpeg_ok = _ffmpeg_available()
    if not ffmpeg_ok:
        report(0.0, "ffmpeg not available — audio will be omitted (install imageio-ffmpeg or ffmpeg system-wide)")

    report(0.0, "Reading video")
    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        raise RuntimeError("Could not open the uploaded video.")

    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    x = max(0, min(width - 1, int(x)))
    y = max(0, min(height - 1, int(y)))
    w = max(1, min(width - x, int(w)))
    h = max(1, min(height - y, int(h)))

    base_mask = np.zeros((height, width), dtype=np.uint8)
    base_mask[y:y + h, x:x + w] = 255
    base_mask = _dilate_mask(base_mask, pixels=6)
    blend_alpha = _feathered_mask(base_mask, feather=10)[:, :, None]  # HxWx1

    # Crop region used for all flow/remap work - padded enough to capture
    # motion, clipped to the frame bounds. This is the same window for every
    # frame since the watermark box itself never moves.
    cx0 = max(0, x - crop_pad)
    cy0 = max(0, y - crop_pad)
    cx1 = min(width, x + w + crop_pad)
    cy1 = min(height, y + h + crop_pad)

    mask_bool = base_mask > 0
    ys_idx, xs_idx = np.where(mask_bool)  # global coords of watermark pixels
    ys_local = ys_idx - cy0
    xs_local = xs_idx - cx0
    crop_h, crop_w = cy1 - cy0, cx1 - cx0

    report(0.02, "Loading frames into memory")
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()

    n = len(frames)
    if n == 0:
        raise RuntimeError("No frames could be read from the video.")

    # Only keep grayscale CROPS around the box - much less memory + no need
    # to gray-convert the full frame every time.
    gray_crops = [
        cv2.cvtColor(f[cy0:cy1, cx0:cx1], cv2.COLOR_BGR2GRAY) for f in frames
    ]

    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)

    result_frames = [None] * n

    for i in range(n):
        frame = frames[i]
        candidates = []  # list of (Mx3 sampled colors, M-bool validity)

        for offset in neighbor_offsets:
            j = i + offset
            if j < 0 or j >= n:
                continue

            flow = dis.calc(gray_crops[i], gray_crops[j], None)
            # flow[y, x] = (dx, dy): displacement from frame i -> frame j, in crop coords
            map_x = (xs_local + flow[ys_local, xs_local, 0]).astype(np.float32)
            map_y = (ys_local + flow[ys_local, xs_local, 1]).astype(np.float32)

            in_bounds = (
                (map_x >= 0) & (map_x <= crop_w - 1) &
                (map_y >= 0) & (map_y <= crop_h - 1)
            )

            # Is the source point (in frame j) itself inside the watermark
            # box region? If yes, that pixel is watermark there too - reject it.
            global_mx = np.clip((map_x + cx0).round().astype(int), 0, width - 1)
            global_my = np.clip((map_y + cy0).round().astype(int), 0, height - 1)
            src_in_box = mask_bool[global_my, global_mx]

            good = in_bounds & (~src_in_box)
            if not np.any(good):
                continue

            sampled = cv2.remap(
                frames[j][cy0:cy1, cx0:cx1],
                map_x.reshape(-1, 1), map_y.reshape(-1, 1),
                interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
            ).reshape(-1, 3)

            candidates.append((sampled, good))

        temporal_crop = frame[cy0:cy1, cx0:cx1].astype(np.float32).copy()
        mask_local = mask_bool[cy0:cy1, cx0:cx1]
        still_missing_local = mask_local.copy()

        if candidates:
            m = len(xs_local)
            stack = np.full((len(candidates), m, 3), np.nan, dtype=np.float32)
            for k, (sampled, good) in enumerate(candidates):
                stack[k, good] = sampled[good]

            with np.errstate(invalid="ignore"):
                median_vals = np.nanmedian(stack, axis=0)  # Mx3
            has_any = ~np.isnan(median_vals[:, 0])

            temporal_crop[ys_local[has_any], xs_local[has_any]] = median_vals[has_any]
            still_missing_local[:, :] = False
            still_missing_local[ys_local[~has_any], xs_local[~has_any]] = True

        if np.any(still_missing_local):
            spatial_mask = (still_missing_local.astype(np.uint8)) * 255
            inpainted = cv2.inpaint(
                temporal_crop.astype(np.uint8), spatial_mask, 3, cv2.INPAINT_TELEA
            )
            temporal_crop[still_missing_local] = inpainted[still_missing_local]

        temporal_crop = np.clip(temporal_crop, 0, 255).astype(np.uint8)

        out_frame = frame.copy()
        crop_alpha = blend_alpha[cy0:cy1, cx0:cx1]
        blended_crop = (
            frame[cy0:cy1, cx0:cx1].astype(np.float32) * (1 - crop_alpha) +
            temporal_crop.astype(np.float32) * crop_alpha
        )
        out_frame[cy0:cy1, cx0:cx1] = np.clip(blended_crop, 0, 255).astype(np.uint8)
        result_frames[i] = out_frame

        if i % 5 == 0 or i == n - 1:
            frac = 0.05 + 0.8 * (i + 1) / n
            report(frac, f"Processing frame {i + 1}/{n}")

    report(0.87, "Writing video")
    tmp_video = output_path + ".video_only.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(tmp_video, fourcc, fps, (width, height))
    for f in result_frames:
        writer.write(f)
    writer.release()

    if ffmpeg_ok:
        report(0.93, "Restoring audio")
        tmp_audio = output_path + ".audio.aac"
        has_audio = _extract_audio(input_path, tmp_audio)
        muxed = _mux_audio(tmp_video, tmp_audio, output_path, has_audio)
        if not muxed:
            report(0.93, "Audio processing failed — using video without audio")
            os.replace(tmp_video, output_path)
        for tmp in (tmp_video, tmp_audio):
            if os.path.exists(tmp):
                os.remove(tmp)
        if muxed and has_audio:
            report(1.0, "Done — watermark removed, audio preserved")
        else:
            report(1.0, "Done — watermark removed (no audio)")
    else:
        report(0.93, "Skipping audio (ffmpeg not available)")
        os.replace(tmp_video, output_path)
        report(1.0, "Done — watermark removed (no audio)")

    return output_path