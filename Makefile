PY := .venv/bin/python
.DEFAULT_GOAL := run

.venv/.ok: requirements.txt
	python3 -m venv .venv
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -r requirements.txt
	@touch $@

run: .venv/.ok          ## gerçek piyasa verisi, sanal para  -> http://localhost:8000
	$(PY) -m sinyal

demo: .venv/.ok         ## sahte veri  -> http://localhost:8000
	$(PY) -m sinyal --demo

history: .venv/.ok      ## doğrulama için geçmiş veriyi indirir (uzun sürer)
	$(PY) -m sinyal.history

validate: .venv/.ok     ## doğrulama kapısını çalıştırır, raporu var/rapor.md'ye yazar
	$(PY) -m sinyal.gate

test: .venv/.ok
	$(PY) -m pytest -q tests

e2e: .venv/.ok
	$(PY) -m playwright install chromium
	$(PY) -m pytest -q e2e

css:
	npx -y tailwindcss@3.4.17 -c web/tailwind.config.js -i web/input.css -o web/app.css --minify

.PHONY: run demo history validate test e2e css
