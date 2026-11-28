#!/bin/bash
# Pure Python: the syntax and the unit tests (fake server on localhost, fake mplayer); nothing is compiled.
set -euo pipefail
cd /project/apps/abs-client
for f in abs-cli absclient/*.py tests/*.py; do
    python3 -I -c "import ast,sys; ast.parse(open('$f').read())"
done
python3 -I -m unittest discover -s tests > /tmp/abs-client-test.log 2>&1 || { cat /tmp/abs-client-test.log; exit 1; }
echo "abs-client: syntax ok, $(grep -o 'Ran [0-9]* tests' /tmp/abs-client-test.log) passed"
