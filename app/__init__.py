import os

from flask import Flask
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import CSRFProtect

from config import DEV_SECRET_KEY, ON_CLOUD_RUN, Config

db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()
migrate = Migrate()

login_manager.login_view = "auth.login"
login_manager.login_message = "Please log in to access that page."
login_manager.login_message_category = "info"


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)
    if ON_CLOUD_RUN and app.config["SECRET_KEY"] == DEV_SECRET_KEY:
        raise RuntimeError("SECRET_KEY is not set. Refusing to start with the public development key.")
    os.makedirs(app.instance_path, exist_ok=True)

    from app.storage import init_storage

    init_storage(app, on_cloud_run=ON_CLOUD_RUN)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)

    from app.auth import bp as auth_bp
    from app.main import bp as main_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)

    from app.market import register_market

    register_market(app)

    @app.after_request
    def security_headers(response):
        # Stop other sites from loading our pages in a hidden frame (clickjacking),
        # stop browsers guessing content types, and keep full URLs out of the
        # Referer header sent to other sites.
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    # Registers the models with SQLAlchemy. Tables are created and changed by
    # migrations (flask db upgrade), not at startup.
    from app import models  # noqa: F401

    return app
