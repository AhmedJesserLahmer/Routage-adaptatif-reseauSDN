#!/bin/bash
# Assemble les images horodatées de chaque segment en une vidéo MP4 (H.264, 1280x720, 25 i/s).
# Les durées réelles entre deux captures sont conservées (concat demuxer + fps constant).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$HERE/work"
OUT="${1:-$HERE/demo.mp4}"
parts=()
for dir in "$WORK"/0*/; do
  name=$(basename "$dir")
  list="$WORK/$name.txt"
  python3 - "$dir" "$list" <<'EOF'
import glob, os, sys
d, out = sys.argv[1], sys.argv[2]
frames = sorted(glob.glob(os.path.join(d, "f*.jpg")))
ts = [int(os.path.basename(f).split("_")[1].split(".")[0]) for f in frames]
with open(out, "w") as fh:
    for i, f in enumerate(frames):
        dur = (ts[i + 1] - ts[i]) / 1000.0 if i + 1 < len(frames) else 0.2
        fh.write("file '%s'\nduration %.3f\n" % (f.replace("'", "'\\''"), max(0.04, dur)))
    if frames:
        fh.write("file '%s'\n" % frames[-1].replace("'", "'\\''"))
print("%s : %d images, %.1f s" % (os.path.basename(d.rstrip('/')), len(frames), (ts[-1] - ts[0]) / 1000.0 if ts else 0))
EOF
  ffmpeg -loglevel error -y -f concat -safe 0 -i "$list" \
    -vf "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=0x0f1419,fps=25,format=yuv420p" \
    -c:v libx264 -preset medium -crf 20 "$WORK/$name.mp4"
  parts+=("$WORK/$name.mp4")
done
: > "$WORK/parts.txt"
for p in "${parts[@]}"; do echo "file '${p//\'/\'\\\'\'}'" >> "$WORK/parts.txt"; done
ffmpeg -loglevel error -y -f concat -safe 0 -i "$WORK/parts.txt" -c copy -movflags +faststart "$OUT"
ffprobe -v error -show_entries format=duration -of default=nw=1 "$OUT"
echo "vidéo : $OUT"
