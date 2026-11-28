# Name: Audiobooks (abs-hildon)
# Sourced by scripts/hildon-run.sh (INSIDE the Workshop) for: make hildon-run APP=abs-client. A fake Audiobookshelf server on localhost (tests/demoserver.py,
# fictional books with pictures), no network, no sound (ABS_PLAYER=none moves a clock instead of cmus).
RUN_SCRIPT=/project/apps/abs-client/abs-hildon
DEMO=/tmp/abs-demo
pkill -f demoserver.py 2>/dev/null || true
rm -rf "$DEMO"
mkdir -p "$DEMO/home"
(setsid python3 /project/apps/abs-client/tests/demoserver.py 0 "$DEMO/cfg" >"$DEMO/server.log" 2>&1 &)
for _ in $(seq 1 40); do [ -f "$DEMO/cfg/config.json" ] && break; sleep 0.25; done
export PYTHONPATH=/project/apps/hildonlite${PYTHONPATH:+:$PYTHONPATH}      # the hildonlite of this repository (the one in the sysroot is the released version)
export ABS_CONFIG=$DEMO/cfg/config.json ABS_CACHE=$DEMO/cache ABS_BOOKS=$DEMO/Audiobooks ABS_PLAYER=none
# screenshots: put lines like "export ABS_TIMEOUT=30" into build/abs-env
if [ -f /project/build/abs-env ]; then . /project/build/abs-env; fi
