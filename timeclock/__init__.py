"""timeclock_v1 — the nursery's timeclock service.

Owns every punch and timesheet. Four clients:
  * the field app (``web/``), served here at ``/`` and also published to
    GitHub Pages so it installs and runs offline on tablets;
  * Viridian, server to server, for desktop clock-in, approvals and PDFs;
  * Payroll admin, through Viridian;
  * Dudleya (shown to employees as PoppyClock), server to server, under
    ``/api/d/*`` (see ``dudleya_api.py``).
"""
import os
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

load_dotenv()

WEB = Path(__file__).resolve().parents[1] / "web"


def create_app():
    from . import api, db, dudleya_api
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
    db.init()
    app.register_blueprint(api.bp)
    app.register_blueprint(dudleya_api.bp)

    allowed = {o.strip().rstrip("/") for o in
               os.environ.get("TIMECLOCK_ALLOWED_ORIGINS", "").split(",") if o.strip()}

    @app.after_request
    def cors(resp):
        origin = (request.headers.get("Origin") or "").rstrip("/")
        if request.path.startswith("/api/") and origin and origin in allowed:
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Vary"] = "Origin"
            resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            resp.headers["Access-Control-Max-Age"] = "600"
        return resp

    @app.before_request
    def preflight():
        if request.method == "OPTIONS" and request.path.startswith("/api/"):
            return "", 204

    @app.errorhandler(HTTPException)
    def http_error(e):
        if request.path.startswith("/api/"):
            return jsonify({"error": e.description or e.name}), e.code
        return e

    @app.get("/")
    def index():
        return send_from_directory(WEB, "index.html")

    @app.get("/<path:name>")
    def static_file(name):
        return send_from_directory(WEB, name)

    return app
