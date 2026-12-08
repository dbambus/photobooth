#!/bin/bash
# Kept for existing autostart entries; start-photobooth.sh does the work,
# including the kiosk browser for the Web GUI.

exec "$(dirname "$0")/start-photobooth.sh" "$@"
