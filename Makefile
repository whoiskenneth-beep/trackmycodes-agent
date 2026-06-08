.PHONY: server watch-processes start-all stop-all install-claude-hooks uninstall-claude-hooks check summary

DB ?= $(CURDIR)/.trackmycodes.sqlite

server:
	python3 -B -m trackmycodes server --db $(DB)

watch-processes:
	python3 -B -m trackmycodes watch-processes --db $(DB)

start-all:
	./scripts/start-all

stop-all:
	./scripts/stop-all

install-claude-hooks:
	./scripts/install-claude-hooks

uninstall-claude-hooks:
	./scripts/install-claude-hooks --remove

check:
	node --check trackmycodes/web/app.js
	node --check trackmycodes/web/history.js
	node --check vscode-extension/extension.js

summary:
	python3 -B -m trackmycodes summary --db $(DB)
