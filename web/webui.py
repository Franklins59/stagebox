#!/usr/bin/env python3
"""
Stagebox Web Application

Flask application factory and entry point.
"""

import os
from flask import Flask

from web import usb_manager
from web.config import VERSION


def create_app():
    """Create and configure the Flask application."""
    
    app = Flask(__name__)
    app.secret_key = os.urandom(24)
    
    # Cleanup any stale USB mounts at startup
    try:
        usb_manager.cleanup_mounts()
    except Exception:
        pass
    
    # Register all blueprints
    from web.routes import register_blueprints
    register_blueprints(app)
    
    print(f"[Stagebox] Version {VERSION}")
    
    return app


# Create app instance for WSGI
app = create_app()


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)
