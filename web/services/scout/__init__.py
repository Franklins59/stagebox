"""ShellyScout - network discovery for Shelly installations.

Stagebox integration of the ShellyScout pipeline. Discovers and classifies
devices on a local subnet, identifies Shelly devices (Gen1/Gen2/Gen3) and
provides input data for downstream Stagebox features (audit, replace, etc).

Pipeline stages:
    Stage 1 (network.scan_subnet): ip, mac, responded_to_ping
    Stage 2 (oui.lookup):          vendor
    Stage 3 (shelly.enrich):       is_shelly, shelly_gen, shelly_model, ...
    Stage 4 (classify.enrich):     is_privacy_mac
"""

__version__ = "0.1.0"
