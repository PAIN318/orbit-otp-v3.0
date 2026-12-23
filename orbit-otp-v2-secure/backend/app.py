from flask import Flask
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix
from .routes import api, ORIGINS

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
CORS(app, origins=ORIGINS, supports_credentials=True)
app.register_blueprint(api, url_prefix="/api")
