# -*- coding: utf-8 -*-
import os
from dotenv import load_dotenv
from flask import Flask

from .database import init_db
from .routes import bp


def create_app() -> Flask:
    load_dotenv()
    app = Flask(__name__)
    app.secret_key = os.getenv("FLASK_SECRET_KEY", "antigravity-voice-studio-2026")
    init_db()
    app.register_blueprint(bp)
    return app
