"""
Stagebox Routes

Blueprint registration for all routes.
"""

from flask import Flask


def register_blueprints(app: Flask):
    """Register all blueprints with the Flask app."""

    # Core routes
    from web.routes import core
    from web.routes import buildings
    from web.routes import devices
    from web.routes import system
    from web.routes import provisioning
    from web.routes import scripts
    from web.routes import updates
    from web.routes import schedules
    from web.routes import diagnostics

    app.register_blueprint(core.bp)
    app.register_blueprint(buildings.bp)
    app.register_blueprint(devices.bp)
    app.register_blueprint(system.bp)
    app.register_blueprint(provisioning.bp)
    app.register_blueprint(scripts.bp)
    app.register_blueprint(updates.bp)
    app.register_blueprint(schedules.bp)
    app.register_blueprint(diagnostics.bp)

    # Admin and advanced routes. The package is called "pro" for
    # historical reasons only.
    from web.routes.pro import admin
    from web.routes.pro import scout
    from web.routes.pro import multi_building
    from web.routes.pro import snapshots
    from web.routes.pro import updates as system_updates
    from web.routes.pro import replace
    from web.routes.pro import usb

    app.register_blueprint(admin.bp)
    app.register_blueprint(scout.bp)
    app.register_blueprint(multi_building.bp)
    app.register_blueprint(snapshots.bp)
    app.register_blueprint(system_updates.bp)
    app.register_blueprint(replace.bp)
    app.register_blueprint(usb.bp)

    print("[Routes] All routes registered")
