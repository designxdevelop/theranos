BLOOD ?= $(if $(wildcard $(HOME)/.blood/bin/blood),$(HOME)/.blood/bin/blood,blood)
PREFIX ?= $(HOME)/.local
SOURCES := $(shell find src -type f -name '*.blood')

.PHONY: all check test verify install clean wasm
all: theranos

theranos: package.blood $(SOURCES)
	$(BLOOD) build --release -o ./theranos

check:
	$(BLOOD) check
	$(BLOOD) lint
	cd examples/blood && $(BLOOD) check && $(BLOOD) lint
	cd examples/ledger/blood && $(BLOOD) check && $(BLOOD) lint
	cd examples/overflow/blood && $(BLOOD) check && $(BLOOD) lint
	cd drop && $(BLOOD) check && $(BLOOD) lint

test:
	$(BLOOD) test
	cd examples/blood && $(BLOOD) test
	cd examples/ledger/blood && $(BLOOD) test
	cd drop && $(BLOOD) test

wasm:
	cd drop && $(BLOOD) build --emit cdylib --target wasm32-unknown-unknown --release -o drop.wasm

# Blood's compiler store has a single writer; keep the verification steps serial.
verify:
	$(MAKE) check
	$(MAKE) test
	$(MAKE) theranos
	python3 tests/integration.py

install: theranos
	install -d "$(DESTDIR)$(PREFIX)/bin"
	install -m 755 ./theranos "$(DESTDIR)$(PREFIX)/bin/theranos"

clean:
	rm -f ./theranos drop/drop.wasm
