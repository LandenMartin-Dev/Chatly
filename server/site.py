import os

from flask import jsonify, send_from_directory

from .common import (
    BASE_DIR,
    app,
)

WEB_DIR = os.path.join(BASE_DIR, "client")


@app.get("/")
def homepage():
    return send_from_directory(WEB_DIR, "index.html")


@app.get("/style/<path:filename>")
def website_style(filename):
    return send_from_directory(os.path.join(WEB_DIR, "style"), filename)


@app.get("/script/<path:filename>")
def website_javascript(filename):
    return send_from_directory(os.path.join(WEB_DIR, "script"), filename)


@app.errorhandler(413)
def file_too_large(error):
    return jsonify({
        "error": "Image exceeds the 10 MB upload limit"
    }), 413
