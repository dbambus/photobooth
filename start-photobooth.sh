#!/bin/bash
# Starts the photobooth, unless it is already running.
#
# Meant for a desktop launcher or autostart: starting a second instance
# would fail with "Could not claim the USB device", because the running one
# holds the camera.
#
# With the Web GUI ([Gui] module = Web) this also opens the page in Chromium
# in kiosk mode once the photobooth is ready, and closes it again when the
# photobooth ends. Set PHOTOBOOTH_BROWSER to use another browser binary, or
# PHOTOBOOTH_BROWSER=none to start the photobooth only.

cd "$(dirname "$0")" || exit 1

PYTHON=.venv/bin/python

for pid in $(pgrep -f 'python -m photobooth' 2>/dev/null); do
    if [ "$(readlink "/proc/$pid/cwd" 2>/dev/null)" = "$PWD" ]; then
        echo "Photobooth is already running (PID $pid)." >&2
        exit 0
    fi
done

# GUI module and address of the Web GUI, from photobooth.cfg and defaults.cfg
read -r MODULE URL < <("$PYTHON" - <<'EOF'
from photobooth.Config import Config

cfg = Config("photobooth.cfg")
host = cfg.get("Gui", "web_host").strip()
# Listening on every address includes this computer.
if host in ("", "0.0.0.0"):
    host = "127.0.0.1"
elif host == "::":
    host = "::1"
if ":" in host:
    host = "[{}]".format(host)
print(cfg.get("Gui", "module"), "http://{}:{}/".format(host, cfg.getInt("Gui", "web_port")))
EOF
)

if [ "$MODULE" != "Web" ] || [ "${PHOTOBOOTH_BROWSER:-}" = "none" ]; then
    exec "$PYTHON" -m photobooth --run "$@"
fi

find_browser() {
    if [ -n "${PHOTOBOOTH_BROWSER:-}" ]; then
        command -v "$PHOTOBOOTH_BROWSER"
        return
    fi
    for name in chromium chromium-browser google-chrome google-chrome-stable; do
        if command -v "$name" >/dev/null; then
            command -v "$name"
            return
        fi
    done
    return 1
}

BROWSER=$(find_browser) || {
    echo "No Chromium found. Install it (apt install chromium) or set" \
         "PHOTOBOOTH_BROWSER. Open $URL by hand meanwhile." >&2
    exec "$PYTHON" -m photobooth --run "$@"
}

"$PYTHON" -m photobooth --run "$@" &
PHOTOBOOTH=$!
BROWSER_PID=

stop() {
    [ -n "$BROWSER_PID" ] && kill "$BROWSER_PID" 2>/dev/null
    # Camera, GUI and worker run as child processes of the photobooth. A
    # signal to the main process alone would leave them behind, still
    # holding the camera and the port.
    pkill -TERM -P "$PHOTOBOOTH" 2>/dev/null
    kill "$PHOTOBOOTH" 2>/dev/null
    wait "$PHOTOBOOTH" 2>/dev/null
    exit 0
}
trap stop INT TERM HUP

# Wait for the web server instead of showing the browser's error page.
for _ in $(seq 120); do
    kill -0 "$PHOTOBOOTH" 2>/dev/null || { wait "$PHOTOBOOTH"; exit $?; }
    "$PYTHON" -c "import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=1)" \
        "$URL" 2>/dev/null && break
    sleep 0.5
done

# Keep the screen on, as far as X allows it from here. Under Wayland this
# has to be switched off in the desktop settings, see INSTALL.md.
if [ -n "${DISPLAY:-}" ] && command -v xset >/dev/null; then
    xset s off -dpms s noblank 2>/dev/null
fi

# A profile of its own: no restored tabs, no crash bubble, no stored state
# from normal browsing.
PROFILE="${XDG_CACHE_HOME:-$HOME/.cache}/photobooth-kiosk"

while kill -0 "$PHOTOBOOTH" 2>/dev/null; do
    "$BROWSER" \
        --kiosk "$URL" \
        --user-data-dir="$PROFILE" \
        --ozone-platform-hint=auto \
        --autoplay-policy=no-user-gesture-required \
        --no-first-run \
        --noerrdialogs \
        --disable-infobars \
        --disable-session-crashed-bubble \
        --disable-features=Translate,TranslateUI \
        --disable-pinch \
        --overscroll-history-navigation=0 \
        --password-store=basic \
        --check-for-update-interval=31536000 \
        >/dev/null 2>&1 &
    BROWSER_PID=$!
    # Close the browser when the photobooth ends by itself.
    (
        while kill -0 "$PHOTOBOOTH" 2>/dev/null; do sleep 1; done
        kill "$BROWSER_PID" 2>/dev/null
    ) &
    WATCHER=$!
    wait "$BROWSER_PID"
    status=$?
    kill "$WATCHER" 2>/dev/null
    BROWSER_PID=

    # Closed on purpose (e.g. Alt+F4): end the photobooth as well.
    # Crashed: open it again.
    if [ "$status" -eq 0 ]; then
        stop
    fi
    kill -0 "$PHOTOBOOTH" 2>/dev/null || break
    echo "Browser ended with status $status, starting it again." >&2
    sleep 2
done

wait "$PHOTOBOOTH"
exit $?
