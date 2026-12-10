#!/usr/bin/env python3
import argparse
import os
import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

# ===================== 可按需微调的参数 =====================
CANVAS_W, CANVAS_H = 1080, 1920   # 输出分辨率（竖屏 1080p）
FPS = 30                          # 输出帧率
SR = 44100                        # 音频采样率

# 微信截图顶部标题栏 / 底部输入框占比
TOP_BAR_RATIO = 0.115
BOTTOM_BAR_RATIO = 0.075

# 默认阅读节奏（单位：秒，已调慢至舒适阅读速度）
COVER_DURATION = 2.0              # 封面图停留时长
FIXED_DURATION = None             # 若想固定每条时长，改成如 1.8；设为 None 则按气泡高度自适应
MIN_MSG_DUR = 1.50                # 最短停留（短词如“啊”）
MAX_MSG_DUR = 3.20                # 最长停留（长段文字/大表情）
HEIGHT_WEIGHT = 5.5               # 气泡高度对时长的加成系数
PAGE_END_EXTRA = 0.60             # 每页最后一条多停一点，方便翻页

# 像素检测阈值
COLOR_THRESH = 15
AVATAR_THRESH = 0.05
MIN_GAP_RATIO = 0.008
# ===========================================================


def natural_key(path: Path):
    return [int(s) if s.isdigit() else s.lower() for s in re.split(r"(\d+)", path.name)]


def decode_and_clean_sfx(audio_path: Path, max_sec: float = 0.48) -> np.ndarray:
    """解码音频、裁掉开头静音，并只保留第一声完整音效（避免包含两声）"""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        tmp_wav = tf.name
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(audio_path),
             "-ac", "2", "-ar", str(SR), "-sample_fmt", "s16", tmp_wav],
            check=True,
        )
        with wave.open(tmp_wav, "rb") as wf:
            raw = wf.readframes(wf.getnframes())
        data = np.frombuffer(raw, dtype=np.int16).reshape(-1, 2).astype(np.float32) / 32768.0
    finally:
        if os.path.exists(tmp_wav):
            os.remove(tmp_wav)

    mono = np.mean(np.abs(data), axis=1)
    peak = float(np.max(mono))
    if peak < 1e-5:
        return data

    # 用 10ms 窗口计算包络
    win = max(1, int(SR * 0.01))
    n_win = len(mono) // win
    env = mono[: n_win * win].reshape(n_win, win).mean(axis=1)
    env_peak = float(np.max(env))

    # 1. 找到第一个有效起音点（向前留 10ms 防止切掉起音）
    active = np.where(env >= env_peak * 0.08)[0]
    start_w = max(0, int(active[0]) - 1) if len(active) else 0
    start_sample = start_w * win

    # 2. 跳过前 120ms，遇到连续 40ms 静音谷即判定第一声结束，且不超过 max_sec
    max_end = min(len(data), start_sample + int(SR * max_sec))
    end_sample = max_end
    quiet_run = 0
    for w in range(start_w + 12, min(n_win, max_end // win)):
        if env[w] < env_peak * 0.05:
            quiet_run += 1
            if quiet_run >= 4:
                end_sample = w * win
                break
        else:
            quiet_run = 0

    clip = data[start_sample:end_sample].copy()
    # 末尾加 20ms 柔和淡出，消除切断爆音
    fade = min(len(clip), int(SR * 0.02))
    if fade > 0:
        clip[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)[:, None]
    return clip


def fit_to_canvas(img: Image.Image) -> Image.Image:
    w, h = img.size
    scale = min(CANVAS_W / w, CANVAS_H / h)
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resample = getattr(Image, "Resampling", Image).LANCZOS
    resized = img.resize((nw, nh), resample)
    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H), (0, 0, 0))
    canvas.paste(resized, ((CANVAS_W - nw) // 2, (CANVAS_H - nh) // 2))
    return canvas


def detect_messages(img: Image.Image):
    arr = np.asarray(img.convert("RGB"))
    H, W, _ = arr.shape

    if H < W * 1.25:
        return [("cover", 0, H)], (0, H)

    y_top = int(H * TOP_BAR_RATIO)
    y_bot = int(H * (1.0 - BOTTOM_BAR_RATIO))
    roi = arr[y_top:y_bot]

    edge_w = max(2, int(W * 0.02))
    margins = np.concatenate([roi[:, :edge_w], roi[:, W - edge_w:]], axis=1)
    bg_color = np.median(margins.reshape(-1, 3), axis=0)

    if np.std(margins) > 25:
        return [("cover", 0, H)], (0, H)

    diff = np.max(np.abs(roi.astype(np.int16) - bg_color.astype(np.int16)), axis=2) > COLOR_THRESH
    row_has_content = diff[:, edge_w : W - edge_w].sum(axis=1) >= max(5, int(W * 0.005))

    raw_spans = []
    in_span = False
    start = 0
    for i, flag in enumerate(row_has_content):
        if flag and not in_span:
            start = i
            in_span = True
        elif not flag and in_span:
            raw_spans.append([start, i])
            in_span = False
    if in_span:
        raw_spans.append([start, len(row_has_content)])

    if not raw_spans:
        return [("cover", 0, H)], (y_top, y_bot)

    min_gap = max(6, int(H * MIN_GAP_RATIO))
    merged = [raw_spans[0]]
    for s, e in raw_spans[1:]:
        if s - merged[-1][1] < min_gap:
            merged[-1][1] = e
        else:
            merged.append([s, e])

    lx1, lx2 = int(W * 0.025), int(W * 0.145)
    rx1, rx2 = int(W * 0.855), int(W * 0.975)
    avatar_h = max(20, int(W * 0.14))

    classified = []
    for s, e in merged:
        if e - s < max(8, int(H * 0.004)):
            continue
        sub = diff[s:e]
        top_slice = sub[: min(e - s, avatar_h)]
        l_score = top_slice[:, lx1:lx2].mean()
        r_score = top_slice[:, rx1:rx2].mean()

        if l_score >= AVATAR_THRESH and l_score >= r_score:
            kind = "left"
        elif r_score >= AVATAR_THRESH and r_score > l_score:
            kind = "right"
        else:
            xs = np.where(sub.any(axis=0))[0]
            cx = (xs[0] + xs[-1]) / 2.0 / W if len(xs) else 0.5
            is_centered_notice = (0.36 <= cx <= 0.64) and ((e - s) < H * 0.065)
            kind = "notice" if is_centered_notice else "attach_prev"

        classified.append([kind, y_top + s, y_top + e])

    messages = []
    pending_y1 = None
    for kind, y1, y2 in classified:
        if kind in ("left", "right"):
            actual_y1 = pending_y1 if pending_y1 is not None else y1
            pending_y1 = None
            messages.append([kind, actual_y1, y2])
        elif kind == "notice":
            if pending_y1 is None:
                pending_y1 = y1
        else:
            if messages:
                messages[-1][2] = y2
            elif pending_y1 is None:
                pending_y1 = y1

    if not messages:
        return [("cover", 0, H)], (y_top, y_bot)

    return [(k, y1, y2) for k, y1, y2 in messages], (y_top, y_bot)


def calc_frames(kind: str, y1: int, y2: int, H: int, is_last: bool, speed: float) -> int:
    if kind == "cover":
        dur = COVER_DURATION
    elif FIXED_DURATION is not None:
        dur = FIXED_DURATION
    else:
        ratio = (y2 - y1) / float(H)
        dur = MIN_MSG_DUR + ratio * HEIGHT_WEIGHT
        dur = max(MIN_MSG_DUR, min(MAX_MSG_DUR, dur))
    if is_last and kind != "cover":
        dur += PAGE_END_EXTRA
    dur = dur / max(0.1, speed)
    return max(1, int(round(dur * FPS)))


def save_preview(img: Image.Image, msgs, bounds, out_path: Path):
    vis = img.convert("RGB").copy()
    draw = ImageDraw.Draw(vis)
    W, H = vis.size
    y_top, y_bot = bounds
    draw.line([(0, y_top), (W, y_top)], fill=(0, 180, 255), width=3)
    draw.line([(0, y_bot), (W, y_bot)], fill=(0, 180, 255), width=3)
    for idx, (kind, y1, y2) in enumerate(msgs, 1):
        color = (255, 165, 0) if kind == "left" else (0, 230, 118) if kind == "right" else (200, 200, 255)
        draw.rectangle([8, y1, W - 8, y2], outline=color, width=4)
        label = f"#{idx} {kind.upper()}"
        draw.rectangle([12, y1 + 4, 180, y1 + 30], fill=color)
        draw.text((18, y1 + 8), label, fill=(0, 0, 0))
    vis.save(out_path)


def main():
    parser = argparse.ArgumentParser(description="微信聊天截图自动逐条弹出+双音效视频生成器（零漂移版）")
    parser.add_argument("--images", default="images", help="原图文件夹路径（默认: images）")
    parser.add_argument("--recv", default="recv.wav", help="收到消息提示音（默认: recv.wav）")
    parser.add_argument("--send", default="send.wav", help="发出消息提示音（默认: send.wav）")
    parser.add_argument("--out", default="output.mp4", help="输出视频路径（默认: output.mp4）")
    parser.add_argument("--speed", type=float, default=1.0, help="整体速度倍率（<1变慢，>1变快，默认: 1.0）")
    parser.add_argument("--max-sfx", type=float, default=0.48, help="单次音效最大截取时长秒（默认: 0.48）")
    parser.add_argument("--preview", action="store_true", help="仅生成切分预览图到 preview/")
    args = parser.parse_args()

    img_dir = Path(args.images)
    exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
    img_paths = sorted([p for p in img_dir.iterdir() if p.suffix.lower() in exts], key=natural_key)
    if not img_paths:
        raise SystemExit(f"在 {img_dir} 中未找到图片文件")

    if args.preview:
        prev_dir = Path("preview")
        prev_dir.mkdir(exist_ok=True)
        for p in img_paths:
            img = Image.open(p)
            msgs, bounds = detect_messages(img)
            save_preview(img, msgs, bounds, prev_dir / f"check_{p.stem}.jpg")
            print(f"[预览] {p.name}: 检测到 {len(msgs)} 条 -> {[m[0] for m in msgs]}")
        return

    recv_snd = decode_and_clean_sfx(Path(args.recv), max_sec=args.max_sfx)
    send_snd = decode_and_clean_sfx(Path(args.send), max_sec=args.max_sfx)
    print(f"音效清洗完成 -> recv: {len(recv_snd)/SR:.2f}s | send: {len(send_snd)/SR:.2f}s")

    # 第 1 遍：扫描所有页面，锁定每一条消息的精确起止帧号
    plan = []          # [(img_path, msgs_with_frames)]
    sound_events = []  # [(frame_idx, snd_type)]
    total_frames = 0
    total_msgs = 0

    for p in img_paths:
        img = Image.open(p).convert("RGB")
        _, H = img.size
        msgs, _ = detect_messages(img)
        page_steps = []
        for i, (kind, y1, y2) in enumerate(msgs):
            is_last = i == len(msgs) - 1
            n_frames = calc_frames(kind, y1, y2, H, is_last, args.speed)
            page_steps.append((kind, y1, y2, is_last, n_frames))
            sound_events.append((total_frames, "send" if kind == "right" else "recv"))
            total_frames += n_frames
            total_msgs += 1
        plan.append((p, page_steps))

    total_sec = total_frames / float(FPS)
    print(f"共 {len(img_paths)} 张图、{total_msgs} 条弹出，精确总时长 {total_sec:.2f} 秒，开始合成音频...")

    # 按精确帧号生成全长音轨（与视频完全同长，零漂移）
    total_samples = int(round(total_sec * SR))
    audio_buf = np.zeros((total_samples, 2), dtype=np.float32)
    for f_idx, snd_type in sound_events:
        snd = send_snd if snd_type == "send" else recv_snd
        start = int(round((f_idx / float(FPS)) * SR))
        end = min(total_samples, start + len(snd))
        if end > start:
            audio_buf[start:end] += snd[: end - start]

    audio_buf = np.clip(audio_buf, -1.0, 1.0)

    tmp_dir = Path(tempfile.mkdtemp(prefix="wechat_vid_"))
    try:
        mixed_wav = tmp_dir / "mixed_audio.wav"
        with wave.open(str(mixed_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes((audio_buf * 32767).astype(np.int16).tobytes())

        # 第 2 遍：直接向 FFmpeg 管道写入精确帧数（无 concat 漂移、不占硬盘临时图）
        ffmpeg_cmd = [
            "ffmpeg", "-y", "-loglevel", "warning",
            "-f", "rawvideo", "-pixel_format", "rgb24",
            "-video_size", f"{CANVAS_W}x{CANVAS_H}",
            "-framerate", str(FPS),
            "-i", "-",
            "-i", str(mixed_wav),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-tune", "stillimage", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            args.out,
        ]
        proc = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE)
        assert proc.stdin is not None

        for page_i, (p, page_steps) in enumerate(plan, 1):
            print(f"正在渲染 [{page_i}/{len(plan)}] {p.name} ({len(page_steps)} 条)...")
            img = Image.open(p).convert("RGB")
            _, H = img.size
            base_arr = np.asarray(img)

            for kind, y1, y2, is_last, n_frames in page_steps:
                if kind == "cover" or is_last:
                    revealed = img
                else:
                    arr = base_arr.copy()
                    cut_y = min(H, y2 + max(10, int(H * 0.008)))
                    arr[cut_y:, :, :] = 0
                    revealed = Image.fromarray(arr)

                frame_bytes = fit_to_canvas(revealed).tobytes()
                for _ in range(n_frames):
                    proc.stdin.write(frame_bytes)

        proc.stdin.close()
        ret = proc.wait()
        if ret != 0:
            raise SystemExit(f"FFmpeg 渲染失败，退出码: {ret}")
        print(f"\n完成！已生成 {args.out}（总时长 {total_sec:.1f} 秒）")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
