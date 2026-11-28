"""
Launch a local ArduCopter SITL instance for AgriVision dashboard testing.

This keeps the simulator process alive until interrupted so the dashboard can
connect to udp:127.0.0.1:14550 using the "Local MAVLink SITL" profile.
"""

import argparse
import signal
import sys
import time

from dronekit_sitl import start_default


def parse_args():
    parser = argparse.ArgumentParser(description="Start local ArduCopter SITL for dashboard testing")
    parser.add_argument("--lat", type=float, default=35.6892, help="Home latitude")
    parser.add_argument("--lon", type=float, default=51.3890, help="Home longitude")
    return parser.parse_args()


def main():
    args = parse_args()
    sitl = start_default(lat=args.lat, lon=args.lon)

    print("=" * 60)
    print("AgriVision SITL is running")
    print("=" * 60)
    print(f"Connection string: {sitl.connection_string()}")
    print(f"Home location: {args.lat:.6f}, {args.lon:.6f}")
    print("Press Ctrl+C to stop the simulator.")

    def shutdown(*_args):
        print("\nStopping SITL...")
        sitl.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()
