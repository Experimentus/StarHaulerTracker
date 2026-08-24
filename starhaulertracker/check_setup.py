"""Run by StarHaulerTracker.bat right before launching the app -- prints a
plain-language summary of the Game.log setup so it's visible in the console
window before it closes (the app itself then runs detached, with no console).

Exit code 0 = Game.log found, safe to continue with no pause.
Exit code 1 = Game.log not found, .bat should pause so the message is seen.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config

cfg = config.load_config()  # creates config.json with an auto-detected path on first run
log_path = cfg.get("log_path") or ""

print()
print("=" * 60)
if log_path and os.path.exists(log_path):
    print("Game.log found:")
    print(f"  {log_path}")
    print("=" * 60)
    print()
    sys.exit(0)

if log_path:
    print("Game.log path is set, but nothing was found there right now:")
    print(f"  {log_path}")
    print()
    print("If Star Citizen isn't running yet, that's fine -- StarHaulerTracker")
    print("will keep watching for it once it's found the path.")
else:
    print("Game.log was NOT found automatically.")
    print()
    print("Once the dashboard opens in your browser, go to:")
    print("  Settings -> Game.log path -> Auto-detect (or type the path in)")
print("=" * 60)
print()
sys.exit(1)
