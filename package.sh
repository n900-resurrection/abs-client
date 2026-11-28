#!/bin/bash
# Package abs-client as a .deb for Maemo 5: make -C apps/abs-client deb
# Output: /project/build/deb/abs-client_<VERSION>-<REV>_armel.deb
set -euo pipefail
PROJ=/project
. "$PROJ/scripts/debpack.sh"

PKG=abs-client
VERSION="${VERSION:-0.2.0}"
STAGE="$PROJ/build/deb/stage-$PKG"
HERE="$PROJ/apps/abs-client"

rm -rf "$STAGE"
mkdir -p "$STAGE/opt/$PKG/absclient" "$STAGE/opt/$PKG/tests" "$STAGE/usr/bin" "$STAGE/DEBIAN"
install -m 755 "$HERE/abs-cli" "$STAGE/opt/$PKG/"
install -m 644 "$HERE"/absclient/*.py "$STAGE/opt/$PKG/absclient/"
install -m 644 "$HERE"/tests/*.py "$STAGE/opt/$PKG/tests/"
install -m 644 "$HERE/README.md" "$HERE/LICENSE" "$STAGE/opt/$PKG/"
# the Python of the phone is not the system one
sed -i '1s|.*|#!/opt/python3/bin/python3|' "$STAGE/opt/$PKG/abs-cli"
ln -s ../../opt/$PKG/abs-cli "$STAGE/usr/bin/abs-cli"

SECTION=user/multimedia
DEPENDS="python3.11, cmus, screen"
DISPLAY_NAME="Audiobookshelf client (terminal)"
SHORT_DESC="A terminal client for an Audiobookshelf server: browse, play, keep the position in sync"
LONG_DESC="abs-cli logs in to your Audiobookshelf server (the token is kept in ~/.config/abs-client/config.json with mode 600, the password is not),
lists and searches the libraries, shows what you are listening to and plays a book with cmus: the files of the book are downloaded to the memory card
(MyDocs/Audiobooks/author/title, with the cover, visible in the file manager; the next file is fetched while you listen) and abs-cli download keeps a whole
book for later without the network. The position is reported to the server every minute and when you stop, so you continue where you left off on any
device. Books made of several files are one book with one position.
Start with: abs-cli login http://server:13378/audiobookshelf USER. Python only, the standard library, no other dependencies. MIT."
debpack_build
