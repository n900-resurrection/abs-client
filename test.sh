TEST_NAME=abs-client
need_pkg abs-client
ok in-path sh -c 'command -v abs-cli'
contains runs "abs-cli" sh -c 'abs-cli --help'
contains version "0.8.0" sh -c 'abs-cli --version'
ok desktop-entry test -r /usr/share/applications/hildon/abs-client.desktop
ok modules sh -c '/opt/python3/bin/python3 -c "import hildonlite; hildonlite.Scale, hildonlite.PannableArea, hildonlite.PickerButton, hildonlite.Dialog"'
ok gui-syntax /opt/python3/bin/python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" /opt/abs-client/abs-hildon
ok cmus sh -c 'command -v cmus-remote && command -v screen'
# the unit tests of the logic and the protocol, here with the Python and the shell of the phone (fake server on localhost, fake cmus-remote script)
contains unit-tests "OK" sh -c 'cd /opt/abs-client && /opt/python3/bin/python3 -m unittest discover -s tests 2>&1 | tail -3'
# the real cmus, started in a screen by our player class: it plays a quiet 4 s tone, the position grows, a seek and a pause work, and it is closed again
contains cmus-real "cmus-ok" sh -c 'cd /opt/abs-client && /opt/python3/bin/python3 -c "
import wave, struct, math, time, subprocess
w = wave.open(\"/tmp/abs-tone.wav\", \"w\"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
w.writeframes(b\"\".join(struct.pack(\"<h\", int(150 * math.sin(i / 10))) for i in range(8000 * 20))); w.close()
from absclient.player import Cmus
p = Cmus(); p.start(\"/tmp/abs-tone.wav\")
time.sleep(2.5); a = p.position()
p.seek_to(10); time.sleep(1.5); b = p.position()
p.toggle(); time.sleep(1); c = p.position(); time.sleep(1.2); d = p.position()
p.stop()
time.sleep(1)
gone = subprocess.call([\"cmus-remote\", \"-Q\"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) != 0
print(\"cmus-ok\" if 1 <= a <= 4 and 10 <= b <= 13 and p.paused is True and abs(c - d) < 0.5 and gone else \"cmus-bad %s\" % [a, b, c, d, gone])"; rm -f /tmp/abs-tone.wav'
