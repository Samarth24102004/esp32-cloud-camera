
import os
import time
import threading
import uuid
import hmac

from flask import Flask, Response, request, abort

app = Flask(__name__)

CAMERA_TOKEN = os.environ.get("CAMERA_TOKEN", "")

# ==========================================
# LIVE STREAM VARIABLES
# ==========================================

latest_frame = None
frame_condition = threading.Condition()

# ==========================================
# DIGITAL CAMERA VARIABLES
# ==========================================

latest_photo = None
photo_id = None
photo_timestamp = None
photo_count = 0

photo_lock = threading.Lock()

# ==========================================
# AUTHENTICATION
# ==========================================

def check_token():

    if not CAMERA_TOKEN:
        abort(503, "Server camera token is not configured")

    supplied_token = request.headers.get("X-Camera-Token", "")

    if not hmac.compare_digest(
        supplied_token.encode(),
        CAMERA_TOKEN.encode()
    ):
        abort(401)

# ==========================================
# HOME PAGE
# ==========================================

@app.get("/")
def home():
    return """
    <!doctype html>
    <html>
    <head>
      <meta name="viewport"
            content="width=device-width, initial-scale=1">

      <title>ESP32 Cloud Camera</title>

      <style>
        body {
            background:#151923;
            color:white;
            text-align:center;
            font-family:Arial;
            padding:20px;
        }

        img {
            width:100%;
            max-width:800px;
            border-radius:12px;
        }
      </style>
    </head>

    <body>
      <h2>ESP32-CAM Cloud Stream</h2>
      <p>Live camera feed</p>

      <img src="/stream" alt="Waiting for camera">

      <hr>

      <h2>ROS CAM</h2>
      <p>Cloud Connected Digital Camera</p>
      <p>Digital camera service is available.</p>

    </body>
    </html>
    """

# ==========================================
# SERVER HEALTH
# ==========================================

@app.get("/health")
def health():
    return {"status": "ok"}

# ==========================================
# LIVE STREAM UPLOAD
# ==========================================

@app.post("/upload")
def upload():

    global latest_frame

    check_token()

    if not request.mimetype or not request.mimetype.startswith("image/"):
        abort(415, "Expected an image")

    data = request.stream.read(500_001)

    if not data or len(data) > 500_000:
        abort(413, "Invalid image size")

    with frame_condition:
        latest_frame = data
        frame_condition.notify_all()

    return {
        "received": True,
        "bytes": len(data)
    }

# ==========================================
# LIVE STREAM GENERATOR
# ==========================================

def generate_stream():

    last_frame = None

    while True:

        with frame_condition:

            updated = frame_condition.wait_for(
                lambda: latest_frame is not None
                and latest_frame is not last_frame,
                timeout=10
            )

            if not updated:
                continue

            frame = latest_frame

        if frame is None:
            continue

        last_frame = frame

        yield (
            b"--frame\r\n"
            b"Content-Type: image/jpeg\r\n"
            b"Content-Length: "
            + str(len(frame)).encode()
            + b"\r\n\r\n"
            + frame
            + b"\r\n"
        )

# ==========================================
# LIVE STREAM ENDPOINT
# ==========================================

@app.get("/stream")
def stream():

    return Response(
        generate_stream(),
        content_type=(
            "multipart/x-mixed-replace; boundary=frame"
        ),
        headers={
            "Cache-Control": "no-store"
        }
    )

# ==========================================
# DIGITAL CAMERA PHOTO UPLOAD
# ==========================================

@app.post("/capture")
def capture():

    global latest_photo
    global photo_id
    global photo_timestamp
    global photo_count

    check_token()

    if request.mimetype != "image/jpeg":
        abort(415, "Expected JPEG image")

    data = request.stream.read(2_000_001)

    if not data or len(data) > 2_000_000:
        abort(413, "Invalid photo size")

    # Basic JPEG signature check
    if not data.startswith(b"\xff\xd8"):
        abort(400, "Invalid JPEG")

    with photo_lock:

        latest_photo = data
        photo_id = uuid.uuid4().hex
        photo_timestamp = time.time()
        photo_count += 1

        result = {
            "received": True,
            "photo_id": photo_id,
            "photo_count": photo_count,
            "bytes": len(data),
            "timestamp": photo_timestamp
        }

    print(
        f"Photo received: {result['photo_id']} "
        f"({len(data)} bytes)",
        flush=True
    )

    return result

# ==========================================
# DOWNLOAD LATEST PHOTOGRAPH
# ==========================================

@app.get("/latest")
def latest():

    check_token()

    with photo_lock:

        if latest_photo is None:
            abort(404, "No photograph available")

        photo = latest_photo
        current_id = photo_id

    return Response(
        photo,
        mimetype="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Photo-ID": current_id
        }
    )

# ==========================================
# PHOTOGRAPH INFORMATION
# ==========================================

@app.get("/photo_info")
def photo_info():

    check_token()

    with photo_lock:

        if latest_photo is None:
            return {
                "available": False,
                "photo_count": 0
            }

        return {
            "available": True,
            "photo_id": photo_id,
            "photo_count": photo_count,
            "timestamp": photo_timestamp,
            "bytes": len(latest_photo)
        }
