import os
import subprocess
import uuid
import time
import traceback
import logging
import json
import re
import textwrap

from dotenv import load_dotenv
load_dotenv()

logging.basicConfig(level=logging.DEBUG, format='%(asctime)s [%(levelname)s] %(message)s')
log = logging.getLogger("tts-ps")

import openai
import requests as http_requests
from PIL import Image, ImageDraw, ImageFont
from flask import Flask, render_template, request, jsonify, send_from_directory

# ---------------------------------------------------------------------------
# API key helpers
# ---------------------------------------------------------------------------

def get_elevenlabs_key():
    return os.environ.get("ELEVENLABS_API_KEY", "")

def get_openai_key():
    return os.environ.get("OPENAI_API_KEY", "")

def get_inworld_key():
    return os.environ.get("INWORLD_API_KEY", "")

# ---------------------------------------------------------------------------
# Ghostscript / PostScript execution
# ---------------------------------------------------------------------------

GS_BIN = "gs"
PS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ps")

def run_ps(script_name, env_vars):
    """Execute a .ps file via Ghostscript with the given -s parameters.
    Returns stdout (the result printed by the PS program)."""
    ps_path = os.path.join(PS_DIR, script_name)
    if not os.path.exists(ps_path):
        raise FileNotFoundError(f"PostScript file not found: {script_name}")

    cmd = [GS_BIN, "-q", "-dNODISPLAY", "-dBATCH"]
    for k, v in env_vars.items():
        cmd.append(f"-s{k}={v}")
    cmd.append(ps_path)

    log.info(f"PS: Running {script_name} with vars={env_vars}")
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        log.error(f"PS STDERR: {result.stderr}")
        raise RuntimeError(f"Ghostscript error: {result.stderr.strip()}")
    output = result.stdout.strip()
    log.info(f"PS: Result = {output!r}")
    return output

# ---------------------------------------------------------------------------
# 10 PostScript-powered feature endpoints
# ---------------------------------------------------------------------------

FEATURES = [
    {
        "id": "reverse",
        "name": "Reverse String",
        "description": "Reverses the input text character-by-character using PostScript stack operations (get, put, loop).",
        "ps_file": "reverse_string.ps",
        "fields": [{"name": "INPUT", "label": "Text", "placeholder": "e.g. hello"}],
        "operators": ["get", "put", "for", "length", "string", "def"],
    },
    {
        "id": "uppercase",
        "name": "Uppercase",
        "description": "Converts text to uppercase via character-code arithmetic (sub 32 from lowercase ASCII).",
        "ps_file": "uppercase.ps",
        "fields": [{"name": "INPUT", "label": "Text", "placeholder": "e.g. hello world"}],
        "operators": ["forall", "ifelse", "sub", "ge", "le", "and", "put"],
    },
    {
        "id": "wordcount",
        "name": "Word Count",
        "description": "Counts words by detecting space-separated tokens with boolean flags on the stack.",
        "ps_file": "word_count.ps",
        "fields": [{"name": "INPUT", "label": "Text", "placeholder": "e.g. the quick brown fox"}],
        "operators": ["forall", "eq", "if", "ifelse", "add", "cvs"],
    },
    {
        "id": "charcount",
        "name": "Character Count",
        "description": "Returns the string length using PostScript's built-in length operator.",
        "ps_file": "char_count.ps",
        "fields": [{"name": "INPUT", "label": "Text", "placeholder": "e.g. PostScript"}],
        "operators": ["length", "cvs", "print"],
    },
    {
        "id": "repeat",
        "name": "Repeat String",
        "description": "Repeats a string N times using the PostScript repeat loop operator.",
        "ps_file": "repeat_string.ps",
        "fields": [
            {"name": "INPUT", "label": "Text", "placeholder": "e.g. ha"},
            {"name": "REPEATS", "label": "Count", "placeholder": "e.g. 3", "type": "number"},
        ],
        "operators": ["repeat", "cvi", "print"],
    },
    {
        "id": "replace",
        "name": "Replace Character",
        "description": "Replaces every occurrence of one character with another using forall + eq comparison.",
        "ps_file": "replace_char.ps",
        "fields": [
            {"name": "INPUT", "label": "Text", "placeholder": "e.g. hello world"},
            {"name": "FROMCH", "label": "Find char", "placeholder": "e.g. o"},
            {"name": "TOCH", "label": "Replace with", "placeholder": "e.g. 0"},
        ],
        "operators": ["forall", "get", "put", "eq", "if", "pop"],
    },
    {
        "id": "palindrome",
        "name": "Palindrome Check",
        "description": "Tests if the string reads the same forwards and backwards, comparing from both ends.",
        "ps_file": "palindrome.ps",
        "fields": [{"name": "INPUT", "label": "Text", "placeholder": "e.g. racecar"}],
        "operators": ["get", "ne", "for", "idiv", "ifelse", "length"],
    },
    {
        "id": "substring",
        "name": "Substring",
        "description": "Extracts a slice from the string using PostScript's getinterval operator.",
        "ps_file": "substring.ps",
        "fields": [
            {"name": "INPUT", "label": "Text", "placeholder": "e.g. hello world"},
            {"name": "START", "label": "Start index", "placeholder": "e.g. 3", "type": "number"},
            {"name": "LENGTH", "label": "Length", "placeholder": "e.g. 5", "type": "number"},
        ],
        "operators": ["getinterval", "cvi", "gt", "ge", "sub"],
    },
    {
        "id": "sort",
        "name": "Sort Characters",
        "description": "Bubble-sorts the characters of the string using nested for loops and gt comparison.",
        "ps_file": "sort_chars.ps",
        "fields": [{"name": "INPUT", "label": "Text", "placeholder": "e.g. dcba"}],
        "operators": ["for", "get", "put", "gt", "copy", "exch", "def"],
    },
    {
        "id": "caesar",
        "name": "Caesar Cipher",
        "description": "Shifts each letter by N positions in the alphabet using modular arithmetic on ASCII codes.",
        "ps_file": "caesar_cipher.ps",
        "fields": [
            {"name": "INPUT", "label": "Text", "placeholder": "e.g. hello"},
            {"name": "SHIFT", "label": "Shift", "placeholder": "e.g. 3", "type": "number"},
        ],
        "operators": ["mod", "add", "sub", "ge", "le", "and", "ifelse", "forall"],
    },
]

# ---------------------------------------------------------------------------
# Inworld TTS voices
# ---------------------------------------------------------------------------

def list_voices_from_inworld():
    if not get_inworld_key():
        return []
    try:
        r = http_requests.get(
            "https://api.inworld.ai/tts/v1/voices",
            headers={"Authorization": f"Basic {get_inworld_key()}"},
            timeout=10,
        )
        r.raise_for_status()
        voices = []
        for v in r.json().get("voices", []):
            vid = v.get("voiceId", "")
            name = v.get("displayName", vid)
            if vid and not vid.startswith("default-"):
                voices.append({"id": vid, "name": name})
        voices.sort(key=lambda v: (v["id"] != "Cedric", v["name"]))
        return voices
    except Exception:
        return [{"id": "Brian", "name": "Brian"}]


# ---------------------------------------------------------------------------
# Image & video helpers (from original app)
# ---------------------------------------------------------------------------

def _get_font(out_w):
    font_size = int(out_w * 0.035)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/SFNSMono.ttf", font_size)
    except OSError:
        try:
            font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", font_size)
        except OSError:
            font = ImageFont.load_default()
    return font, font_size


def split_sentences(text):
    parts = re.split(r'(?<=[.!?])\s+', text.strip())
    return [s for s in parts if s]


def render_highlighted_frames(text, out_w, out_h, audio_dur, audio_dir, base):
    bg_color = (15, 23, 42)
    normal_color = (100, 116, 139)
    highlight_color = (253, 224, 71)
    font, font_size = _get_font(out_w)
    padding = int(out_w * 0.08)
    max_chars = int((out_w - 2 * padding) / (font_size * 0.6))
    line_spacing = int(font_size * 0.5)

    sentences = split_sentences(text)
    if not sentences:
        sentences = [text]

    wrapped_sentences = [textwrap.fill(s, width=max_chars) for s in sentences]

    total_chars = sum(len(s) for s in sentences) or 1
    raw_durations = [(len(s) / total_chars) * audio_dur for s in sentences]
    min_dur = 2.0
    durations = [max(d, min_dur) for d in raw_durations]
    dur_total = sum(durations)
    if dur_total > 0:
        scale = audio_dur / dur_total
        durations = [d * scale for d in durations]

    tmp = Image.new("RGB", (out_w, 100))
    tmp_draw = ImageDraw.Draw(tmp)
    sentence_tops = []
    sentence_bottoms = []
    y = padding + line_spacing * 2
    for ws in wrapped_sentences:
        sentence_tops.append(y)
        bbox = tmp_draw.textbbox((padding, y), ws, font=font)
        y = bbox[3] + line_spacing
        sentence_bottoms.append(bbox[3])

    total_text_h = y
    canvas_h = total_text_h + out_h

    frames = []
    for active_idx in range(len(sentences)):
        canvas = Image.new("RGB", (out_w, canvas_h), color=bg_color)
        draw = ImageDraw.Draw(canvas)
        for i, ws in enumerate(wrapped_sentences):
            color = highlight_color if i == active_idx else normal_color
            draw.text((padding, sentence_tops[i]), ws, fill=color, font=font)

        active_top = sentence_tops[active_idx]
        crop_top = int(active_top - out_h * 0.3)
        crop_top = max(0, min(crop_top, canvas_h - out_h))
        frame = canvas.crop((0, crop_top, out_w, crop_top + out_h))
        frame_path = os.path.join(audio_dir, f"{base}_frame_{active_idx}.png")
        frame.save(frame_path)
        frames.append((frame_path, durations[active_idx]))

    return frames


def make_video_from_frames(frames, wav_path, video_path):
    concat_dir = os.path.dirname(video_path)
    concat_path = os.path.join(concat_dir, f"{os.path.basename(video_path)}_concat.txt")
    with open(concat_path, "w") as f:
        for img_path, dur in frames:
            f.write(f"file '{img_path}'\n")
            f.write(f"duration {dur:.4f}\n")
        f.write(f"file '{frames[-1][0]}'\n")

    subprocess.run([
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", concat_path,
        "-i", wav_path,
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k",
        "-pix_fmt", "yuv420p",
        "-shortest", video_path,
    ], capture_output=True, check=True)

    os.remove(concat_path)
    for img_path, _ in frames:
        os.remove(img_path)


# ---------------------------------------------------------------------------
# Flask app
# ---------------------------------------------------------------------------

app = Flask(__name__)
AUDIO_DIR = os.path.join(app.static_folder, "audio")
os.makedirs(AUDIO_DIR, exist_ok=True)
HISTORY_FILE = os.path.join(app.root_path, "question_history.json")


def load_history():
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE) as f:
            return json.load(f)
    return []


def save_history(history):
    with open(HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=2)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template(
        "index.html",
        features=FEATURES,
        el_voices=list_voices_from_inworld(),
        has_openai=bool(get_openai_key()),
    )


@app.route("/ps/<feature_id>", methods=["POST"])
def run_postscript_feature(feature_id):
    """Execute one of the 10 PostScript features via Ghostscript."""
    feature = next((f for f in FEATURES if f["id"] == feature_id), None)
    if not feature:
        return jsonify({"error": f"Unknown feature: {feature_id}"}), 404

    data = request.get_json(silent=True) or {}
    env_vars = {}
    for field in feature["fields"]:
        val = (data.get(field["name"]) or "").strip()
        if not val:
            return jsonify({"error": f"{field['label']} is required"}), 400
        env_vars[field["name"]] = val

    try:
        result = run_ps(feature["ps_file"], env_vars)
        return jsonify({"result": result})
    except Exception as e:
        log.error(f"PS feature {feature_id} error: {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/ps-source/<feature_id>")
def get_ps_source(feature_id):
    """Return the raw PostScript source code for a feature."""
    feature = next((f for f in FEATURES if f["id"] == feature_id), None)
    if not feature:
        return jsonify({"error": "Unknown feature"}), 404
    ps_path = os.path.join(PS_DIR, feature["ps_file"])
    with open(ps_path) as f:
        return jsonify({"source": f.read(), "filename": feature["ps_file"]})


@app.route("/synthesize", methods=["POST"])
def synthesize():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({"error": "Text is required"}), 400
    try:
        return _do_synthesize(data, text)
    except Exception as e:
        log.error(f"SYNTHESIZE ERROR: {e}")
        log.error(traceback.format_exc())
        return jsonify({"error": str(e)}), 500


def _do_synthesize(data, text):
    import base64
    t0 = time.time()
    base = uuid.uuid4().hex
    wav_path = os.path.join(AUDIO_DIR, f"{base}.wav")
    mp3_path = os.path.join(AUDIO_DIR, f"{base}.mp3")
    log.info(f"=== SYNTHESIZE START === text_len={len(text)} base={base}")

    if get_inworld_key():
        iw_voice = data.get("el_voice_id") or "Brian"
        log.info(f"TTS: Inworld voice={iw_voice}")

        chunks = []
        sentences = split_sentences(text)
        current_chunk = ""
        for s in sentences:
            if len(current_chunk) + len(s) > 1000 and current_chunk:
                chunks.append(current_chunk.strip())
                current_chunk = s + " "
            else:
                current_chunk += s + " "
        if current_chunk.strip():
            chunks.append(current_chunk.strip())
        if not chunks:
            chunks = [text]

        chunk_files = []
        for i, chunk in enumerate(chunks):
            r = http_requests.post(
                "https://api.inworld.ai/tts/v1/voice",
                headers={
                    "Authorization": f"Basic {get_inworld_key()}",
                    "Content-Type": "application/json",
                },
                json={"text": chunk, "voiceId": iw_voice, "modelId": "inworld-tts-1.5-max"},
                timeout=60,
            )
            r.raise_for_status()
            audio_b64 = r.json().get("audioContent", "")
            audio_data = base64.b64decode(audio_b64)
            cp = os.path.join(AUDIO_DIR, f"{base}_chunk{i}.mp3")
            with open(cp, "wb") as f:
                f.write(audio_data)
            chunk_files.append(cp)

        if len(chunk_files) == 1:
            os.rename(chunk_files[0], mp3_path)
        else:
            concat_path = os.path.join(AUDIO_DIR, f"{base}_concat.txt")
            with open(concat_path, "w") as f:
                for cf in chunk_files:
                    f.write(f"file '{cf}'\n")
            subprocess.run([
                "ffmpeg", "-y", "-f", "concat", "-safe", "0",
                "-i", concat_path, "-c", "copy", mp3_path,
            ], capture_output=True, check=True)
            os.remove(concat_path)
            for cf in chunk_files:
                os.remove(cf)

        subprocess.run(["ffmpeg", "-y", "-i", mp3_path, wav_path],
                       capture_output=True, check=True)
    else:
        # Offline macOS say fallback
        voice = data.get("voice_id") or "Samantha"
        rate = int(data.get("rate") or 180)
        aiff_path = os.path.join(AUDIO_DIR, f"{base}.aiff")
        subprocess.run(["say", "-v", voice, "-r", str(rate), "-o", aiff_path, "--", text], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16", aiff_path, wav_path], check=True)
        subprocess.run(["ffmpeg", "-y", "-i", aiff_path, "-q:a", "2", mp3_path],
                       capture_output=True, check=True)
        os.remove(aiff_path)

    result = {
        "url": f"/static/audio/{base}.wav",
        "mp3_url": f"/static/audio/{base}.mp3",
    }

    # Generate video if requested
    if data.get("generate_video"):
        orientation = data.get("orientation", "portrait")
        resolution = data.get("resolution", "1080p")
        resolutions = {
            ("landscape", "720p"): (1280, 720),
            ("landscape", "1080p"): (1920, 1080),
            ("portrait", "720p"): (720, 1280),
            ("portrait", "1080p"): (1080, 1920),
        }
        out_w, out_h = resolutions.get((orientation, resolution), (1080, 1920))

        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", wav_path],
            capture_output=True, text=True,
        )
        audio_dur = float(probe.stdout.strip())
        video_path = os.path.join(AUDIO_DIR, f"{base}.mp4")
        frames = render_highlighted_frames(text, out_w, out_h, audio_dur, AUDIO_DIR, base)
        make_video_from_frames(frames, wav_path, video_path)
        result["video_url"] = f"/static/audio/{base}.mp4"

    log.info(f"=== SYNTHESIZE DONE === total={time.time()-t0:.1f}s")
    return jsonify(result)


@app.route("/ask-ai", methods=["POST"])
def ask_ai():
    if not get_openai_key():
        return jsonify({"error": "OpenAI API key not configured"}), 400

    data = request.get_json(silent=True) or {}
    question = (data.get("question") or "").strip()
    if not question:
        return jsonify({"error": "Question is required"}), 400

    target_chars = data.get("target_chars")
    target_duration = data.get("target_duration")
    if target_duration:
        target_chars = int(target_duration) * 15
    if not target_chars:
        target_chars = 1700
    target_chars = max(200, min(int(target_chars), 20000))

    system_prompt = (
        f"You are a helpful assistant. Provide detailed, thorough answers suitable "
        f"for being read aloud as speech. Your response must be approximately "
        f"{target_chars} characters long. Elaborate with examples, context, and "
        f"explanation to reach the target length. Do not use markdown, bullet points, "
        f"or special formatting."
    )

    client = openai.OpenAI(api_key=get_openai_key())
    try:
        resp = client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": question},
            ],
        )
        answer = resp.choices[0].message.content.strip()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    history = load_history()
    history.insert(0, {
        "id": uuid.uuid4().hex[:8],
        "question": question,
        "answer": answer,
        "target_chars": target_chars,
    })
    save_history(history[:50])

    return jsonify({"text": answer})


@app.route("/history", methods=["GET"])
def get_history():
    return jsonify(load_history())


@app.route("/history/<item_id>", methods=["DELETE"])
def delete_history(item_id):
    history = load_history()
    history = [h for h in history if h["id"] != item_id]
    save_history(history)
    return jsonify({"ok": True})


@app.route("/static/audio/<path:name>")
def audio(name):
    return send_from_directory(AUDIO_DIR, name)


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5076, use_reloader=False)
