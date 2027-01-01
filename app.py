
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
# REMOTE SHUTTER VARIABLES
# ==========================================

capture_request_id = None
capture_requested_at = 0

command_lock = threading.Lock()

COMMAND_TIMEOUT = 120

# ==========================================
# TOKEN AUTHENTICATION
# ==========================================

def check_token():

    if not CAMERA_TOKEN:
        abort(503, "Server camera token is not configured")

    supplied_token = request.headers.get(
        "X-Camera-Token", ""
    )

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

      <title>ROS CAM - Cloud Camera</title>

      <style>

        body {
            background: #151923;
            color: white;
            text-align: center;
            font-family: Arial;
            padding: 20px;
        }

        img {
            width: 100%;
            max-width: 800px;
            border-radius: 12px;
        }

        .card {
            background: #202633;
            padding: 20px;
            margin: 20px auto;
            max-width: 800px;
            border-radius: 12px;
        }

        .online {
            color: #00ff88;
        }

      </style>

    </head>

    <body>

      <h1>ROS CAM</h1>

      <p>Cloud Connected Digital Camera</p>

      <div class="card">

        <h2>Server Status</h2>

        <p class="online">SERVER ONLINE</p>

      </div>

      <div class="card">

        <h2>ESP32-CAM Live Stream</h2>

        <img src="/stream" alt="Waiting for camera">

      </div>

      <div class="card">

        <h2>Digital Camera</h2>

        <p>Remote shutter control enabled</p>

        <p>Raspberry Pi + ESP32-CAM</p>

        <p>Cloud photograph transfer enabled</p>

      </div>

    </body>

    </html>
    """

# ==========================================
# SERVER HEALTH
# ==========================================

@app.get("/health")
def health():

    return {
        "status": "ok"
    }

# ==========================================
# LIVE STREAM FRAME UPLOAD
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
# RASPBERRY PI REMOTE SHUTTER TRIGGER
# ==========================================

@app.post("/trigger")
def trigger():

    global capture_request_id
    global capture_requested_at

    check_token()

    with command_lock:

        capture_request_id = uuid.uuid4().hex

        capture_requested_at = time.time()

        result = {
            "status": "success",
            "command": "capture",
            "request_id": capture_request_id
        }

    print(
        f"Remote shutter triggered: "
        f"{result['request_id']}",
        flush=True
    )

    return result

# ==========================================
# ESP32-CAM COMMAND CHECK
# ==========================================

@app.get("/command")
def command():

    global capture_request_id

    check_token()

    with command_lock:

        if capture_request_id is not None:

            elapsed = time.time() - capture_requested_at

            if elapsed < COMMAND_TIMEOUT:

                return {
                    "capture": True,
                    "request_id": capture_request_id
                }, 200, {
                    "Cache-Control": "no-store"
                }

            else:

                print(
                    "Capture request expired",
                    flush=True
                )

                capture_request_id = None

        return {
            "capture": False
        }, 200, {
            "Cache-Control": "no-store"
        }

# ==========================================
# DIGITAL PHOTOGRAPH UPLOAD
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

    # Basic JPEG signature validation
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
        f"Photo received: {result['photo_id']}",
        flush=True
    )

    print(
        f"Photo size: {len(data)} bytes",
        flush=True
    )

    return result

# ==========================================
# CAPTURE COMMAND ACKNOWLEDGEMENT
# ==========================================

@app.post("/command_ack")
def command_ack():

    global capture_request_id

    check_token()

    data = request.get_json(silent=True) or {}

    received_id = data.get("request_id")

    with command_lock:

        if (
            capture_request_id is not None
            and received_id == capture_request_id
        ):

            capture_request_id = None

            print(
                "Capture command acknowledged",
                flush=True
            )

            return {
                "acknowledged": True
            }

    return {
        "acknowledged": False
    }, 409

# ==========================================
# DOWNLOAD LATEST PHOTOGRAPH
# ==========================================

@app.get("/latest")
def latest():

    check_token()

    with photo_lock:

        if latest_photo is None:

            abort(
                404,
                "No photograph available"
            )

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
            }, 200, {
                "Cache-Control": "no-store"
            }

        return {
            "available": True,
            "photo_id": photo_id,
            "photo_count": photo_count,
            "timestamp": photo_timestamp,
            "bytes": len(latest_photo)
        }, 200, {
            "Cache-Control": "no-store"
        }

# ==========================================
# LOCAL SERVER EXECUTION
# ==========================================

if __name__ == "__main__":

    port = int(os.environ.get("PORT", 5000))

    app.run(
        host="0.0.0.0",
        port=port,
        threaded=True
    )
