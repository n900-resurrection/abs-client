"""A demo server for the emulator and the screenshots: fictional books with pictures, in the same fake server as the tests.
python3 tests/demoserver.py PORT FOLDER [LISTEN [PUBLIC]]   (the folder gets config.json with the token for ABS_CONFIG; LISTEN 0.0.0.0 and PUBLIC the address of
this computer let a phone use the demo)"""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakeserver as F

BOOKS = [("The Lighthouse Keeper", "Ada Example", 27300), ("Maps of Nowhere", "Bo Sample", 43200), ("A Winter in Little Harbor", "Cy Imaginary", 36100),
         ("The Clockmaker's Daughter", "Dee Fictional", 52800), ("Letters from the Orchard", "Ada Example", 19800),
         ("Salt and Starlight", "Eli Pretend", 61000), ("The Quiet Engine", "Bo Sample", 30400), ("Kitchen Table Stories", "Fay Invented", 14900),
         ("Under the Paper Moon", "Gus Notreal", 47500), ("The Cartographer's Dog", "Cy Imaginary", 25200)]
COLORS = ["#3b6ea5", "#a5523b", "#4f8a4f", "#8a4f8a", "#b59b3a", "#3a9ba5", "#7a7a7a", "#a53b5e", "#5e3ba5", "#3ba56a"]


def make():
    F.BOOKS[:] = []
    for n, (title, author, dur) in enumerate(BOOKS):
        i = "d%d" % n
        F.BOOKS.append({"id": i, "mediaType": "book", "media": {"duration": float(dur), "metadata": {
            "title": title, "authorName": author, "narratorName": "Hal Reader", "description": "A story for a long evening. Nothing here is real: the title, the author "
            "and this text are made up for the demo of the client."}}})
        half = dur / 2.0
        F.FILES[i] = [(i + "a", half), (i + "b", half)]
        F.DATA[i + "a"], F.DATA[i + "b"] = b"a" * 20000, b"b" * 20000
        out = subprocess.run(["convert", "-size", "128x128", "gradient:%s-#181818" % COLORS[n % len(COLORS)], "jpeg:-"], capture_output=True)
        if out.returncode == 0 and out.stdout:
            F.COVERS[i] = out.stdout


if __name__ == "__main__":
    port, folder = int(sys.argv[1]), sys.argv[2]
    make()
    srv = F.Fake(*(sys.argv[3:5] or ()))
    srv.state.progress["d1"] = {"currentTime": 12000, "progress": 12000 / 43200.0}
    srv.state.progress["d3"] = {"currentTime": 3000, "progress": 3000 / 52800.0}
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "config.json"), "w") as f:
        json.dump({"server": srv.base, "token": F.TOKEN, "user": "demo"}, f)
    print(srv.base, flush=True)
    while True:
        time.sleep(3600)
