"""Require explicit opt-in for both remote audio and live desktop control."""
import argparse

def live_requested(argv: list[str]) -> bool:
    parser = argparse.ArgumentParser(description="Preview the Windows overlay offline by default.", allow_abbrev=False)
    parser.add_argument("--live", action="store_true", help="Enable real desktop actions")
    parser.add_argument("--cloudflare", action="store_true", help="Upload speech segments for Urdu transcription")
    args = parser.parse_args(argv)
    if args.live != args.cloudflare:
        parser.error("Live voice requires both --cloudflare and --live.")
    return args.live
