"""Constants for the AirRadar integration."""

DOMAIN = "airradar"
VERSION = "1.0.3"

CONF_DISTANCE_KM = "distance_km"
CONF_ALTITUDE_M = "altitude_m"
CONF_POLL_INTERVAL = "poll_interval"
CONF_NOTIFICATIONS = "notifications"
CONF_NOTIFY_SERVICE = "notify_service"

DEFAULT_DISTANCE_KM = 2.0
DEFAULT_ALTITUDE_M = 5000
DEFAULT_POLL_INTERVAL = 15
DEFAULT_NOTIFICATIONS = True
DEFAULT_NOTIFY_SERVICE = ""

MIN_DISTANCE_KM = 0.5
MAX_DISTANCE_KM = 20.0
MIN_ALTITUDE_M = 500
MAX_ALTITUDE_M = 15000
MIN_POLL_INTERVAL = 10
MAX_POLL_INTERVAL = 60

HYSTERESIS_KM = 1.0
MAX_POSITION_AGE = 45
MIN_PASSAGE_GRACE = 90
MAX_RADAR_AIRCRAFT = 30
MAX_PASSAGES = 200
CONF_PASSAGE_SOURCE = "passage_source"
CONF_CYD_TOPIC = "cyd_topic"
PASSAGE_CLOUD = "cloud"
PASSAGE_CYD = "cyd"
DEFAULT_CYD_TOPIC = "cyd_air_radar/event/pass"

ADSB_PROVIDERS = (
    ("ADSB.lol", "https://api.adsb.lol/v2/point/{lat}/{lon}/{radius_nm}", 180),
    ("adsb.fi", "https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{radius_nm}", 1),
    ("Airplanes.live", "https://api.airplanes.live/v2/point/{lat}/{lon}/{radius_nm}", 1),
)
ADSBDB_URL = "https://api.adsbdb.com/v0/callsign/{callsign}"

USER_AGENT = f"HomeAssistant-AirRadar/{VERSION} (+https://github.com/LoBidouille/airradar)"
