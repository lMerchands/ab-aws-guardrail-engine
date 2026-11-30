SHELL := /bin/zsh
.DEFAULT_GOAL := pipeline

ROOT_DIR := $(abspath .)
VENV := $(ROOT_DIR)/.venv
PYTHON := $(VENV)/bin/python
DBT := $(VENV)/bin/dbt

EMULATOR_DIR := $(ROOT_DIR)/.aws-emulator/9297
CA_BUNDLE := $(EMULATOR_DIR)/ca.pem
CREDS_FILE := $(EMULATOR_DIR)/emulator_credentials
DUCKDB_PATH := $(ROOT_DIR)/data/ab_experiments.duckdb
S3_BUCKET := ab-experiment-lake

.PHONY: setup up ingest transform analyze pipeline down clean

setup:
	@if command -v uv >/dev/null 2>&1; then \
		uv venv --python 3.12 $(VENV); \
		uv pip install --python $(PYTHON) -r requirements.txt; \
	else \
		python3 -m venv $(VENV); \
		$(PYTHON) -m pip install --upgrade pip; \
		$(PYTHON) -m pip install -r requirements.txt; \
	fi

up:
	@mkdir -p $(ROOT_DIR)/.aws-emulator $(ROOT_DIR)/data
	docker compose up -d --build
	@echo "Waiting for aws-emulator on https://127.0.0.1:9297 ..."
	@for i in $$(seq 1 30); do \
		if [ -f "$(CA_BUNDLE)" ] && [ -f "$(CREDS_FILE)" ] && \
		   curl -fsS --cacert "$(CA_BUNDLE)" https://127.0.0.1:9297/__admin/health | grep -q ok; then \
			echo "aws-emulator is healthy."; \
			exit 0; \
		fi; \
		sleep 1; \
	done; \
	echo "Timed out waiting for aws-emulator"; \
	exit 1

ingest:
	AWS_ENDPOINT_URL=https://127.0.0.1:9297 \
	AWS_CA_BUNDLE=$(CA_BUNDLE) \
	AWS_SHARED_CREDENTIALS_FILE=$(CREDS_FILE) \
	AWS_EC2_METADATA_DISABLED=true \
	AWS_DISABLE_HOST_PREFIX_INJECTION=true \
	AWS_REGION=us-east-1 \
	S3_BUCKET=$(S3_BUCKET) \
	$(PYTHON) src/generate_logs.py

transform:
	@mkdir -p $(ROOT_DIR)/data
	@set -e; \
	CREDS=$$($(PYTHON) -c "import configparser; p=configparser.ConfigParser(); p.read('$(CREDS_FILE)'); s='default' if p.has_section('default') else p.sections()[0]; print(p.get(s,'aws_access_key_id') + ' ' + p.get(s,'aws_secret_access_key'))"); \
	export AWS_ACCESS_KEY_ID=$${CREDS%% *}; \
	export AWS_SECRET_ACCESS_KEY=$${CREDS#* }; \
	export AWS_REGION=us-east-1; \
	export AWS_CA_BUNDLE=$(CA_BUNDLE); \
	export DUCKDB_S3_ENDPOINT=127.0.0.1:9297; \
	export DUCKDB_PATH=$(DUCKDB_PATH); \
	export S3_BUCKET=$(S3_BUCKET); \
	cd dbt_project && $(DBT) run --profiles-dir . && $(DBT) test --profiles-dir .

analyze:
	DUCKDB_PATH=$(DUCKDB_PATH) $(PYTHON) src/analyze_experiment.py

pipeline: setup up ingest transform analyze

down:
	docker compose down

clean: down
	rm -rf $(VENV) $(ROOT_DIR)/.aws-emulator $(ROOT_DIR)/data \
		dbt_project/target dbt_project/logs dbt_project/dbt_packages
