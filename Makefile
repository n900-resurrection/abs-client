# abs-client: an Audiobookshelf client in Python (standard library only). Targets and conventions: ../../mk/app.mk
override APP := abs-client
VERSION ?= 0.2.0
REV     ?= 1maemo1
RUN_CMD := /usr/bin/abs-cli --help
include ../../mk/app.mk

# the sources are in subdirectories, which the stamps of app.mk do not look at: the build (tests) and the package are redone when they change
$(ROOT)/build/stamps/abs-client-$(VERSION).built $(ROOT)/build/stamps/abs-client-$(VERSION)-$(REV).packaged: $(wildcard $(ROOT)/apps/abs-client/absclient/*.py $(ROOT)/apps/abs-client/tests/*.py)
