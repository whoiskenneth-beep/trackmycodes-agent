.PHONY: server watch-processes start-all stop-all install-launch-agents uninstall-launch-agents install-claude-hooks uninstall-claude-hooks test check calibrate summary

DB ?= $(CURDIR)/.trackmycodes.sqlite

server:
	python3 -B -m trackmycodes server --db $(DB)

watch-processes:
	python3 -B -m trackmycodes watch-processes --db $(DB)

start-all:
	./scripts/start-all

stop-all:
	./scripts/stop-all

install-launch-agents:
	./scripts/install-launch-agents

uninstall-launch-agents:
	./scripts/uninstall-launch-agents

install-claude-hooks:
	./scripts/install-claude-hooks

uninstall-claude-hooks:
	./scripts/install-claude-hooks --remove

test:
	python3 -B -m unittest discover -s tests -p 'test*.py'

check: test
	node --check trackmycodes/web/app.js
	node --check trackmycodes/web/history.js
	node --check vscode-extension/extension.js

calibrate:
	python3 -B -m trackmycodes track --agent calibration-agent --heartbeat-seconds 1 --db $(DB) -- python3 -c "import time; print('planning'); time.sleep(1); print('generating code'); time.sleep(1); print('done')"

summary:
	python3 -B -m trackmycodes summary --db $(DB)
