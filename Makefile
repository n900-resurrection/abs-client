# abs-client: an Audiobookshelf client in Python (standard library only). Targets and conventions: ../../mk/app.mk
override APP := abs-client
VERSION ?= 0.5.1
REV     ?= 1maemo1
DEPS    := hildonlite
RUN_CMD := /usr/bin/abs-hildon
ICON_OUT := icons/64.png
include ../../mk/app.mk

# the sources are in subdirectories, which the stamps of app.mk do not look at: the build (tests) and the package are redone when they change
$(ROOT)/build/stamps/abs-client-$(VERSION).built $(ROOT)/build/stamps/abs-client-$(VERSION)-$(REV).packaged: $(wildcard $(ROOT)/apps/abs-client/absclient/*.py $(ROOT)/apps/abs-client/tests/*.py)
