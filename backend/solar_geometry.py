"""Approximate geometric solar elevation and azimuth from NOAA equations."""
import math
from datetime import timezone
from calendar import isleap


def solar_position(captured_at, latitude, longitude):
    """Use only timezone-aware capture times and WGS84 locations."""
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError('Solar geometry requires a capture timestamp with UTC offset')
    utc = captured_at.astimezone(timezone.utc)
    minutes = utc.hour * 60 + utc.minute + utc.second / 60 + utc.microsecond / 60_000_000
    year_days = 366 if isleap(utc.year) else 365
    gamma = math.tau / year_days * (utc.timetuple().tm_yday - 1 + (minutes - 720) / 1440)
    equation_of_time = 229.18 * (
        .000075 + .001868 * math.cos(gamma) - .032077 * math.sin(gamma)
        - .014615 * math.cos(2 * gamma) - .040849 * math.sin(2 * gamma)
    )
    declination = (
        .006918 - .399912 * math.cos(gamma) + .070257 * math.sin(gamma)
        - .006758 * math.cos(2 * gamma) + .000907 * math.sin(2 * gamma)
        - .002697 * math.cos(3 * gamma) + .001480 * math.sin(3 * gamma)
    )
    hour_angle = math.radians((minutes + equation_of_time + 4 * longitude) % 1440 / 4 - 180)
    latitude_rad = math.radians(latitude)
    sine_elevation = (math.sin(latitude_rad) * math.sin(declination)
                      + math.cos(latitude_rad) * math.cos(declination) * math.cos(hour_angle))
    elevation = math.degrees(math.asin(max(-1.0, min(1.0, sine_elevation))))
    east = -math.cos(declination) * math.sin(hour_angle)
    north = (math.cos(latitude_rad) * math.sin(declination)
             - math.sin(latitude_rad) * math.cos(declination) * math.cos(hour_angle))
    azimuth = None if math.hypot(east, north) < 1e-9 else round(math.degrees(math.atan2(east, north)) % 360, 2) % 360
    return {'elevation_deg': round(elevation, 2), 'azimuth_deg': azimuth,
            'method': 'noaa_fractional_year_geometric', 'timestamp_utc': utc.isoformat()}
