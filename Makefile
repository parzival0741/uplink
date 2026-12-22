REGISTRY ?= local
VERSION ?= 0.17.0-alpha.1

.PHONY: package images push
package:
	helm lint charts/uplink
	helm package charts/uplink

images:
	docker build --target web -t $(REGISTRY)/uplink-web:$(VERSION) .
	docker build -t $(REGISTRY)/uplink:$(VERSION) .

push: images
	docker push $(REGISTRY)/uplink-web:$(VERSION)
	docker push $(REGISTRY)/uplink:$(VERSION)

PYTHON ?= python3
export PYTHONPATH := $(CURDIR)/backend/src

.PHONY: test test-chart test-browser run
test:
	env -u DATABASE_URL -u UPLINK_ROLE -u UPLINK_AUTH -u UPLINK_PASSWORD -u PASSWORD_FILE -u UPLINK_TOKEN -u TOKEN_FILE $(PYTHON) -m unittest discover -v -s tests/unit

test-browser:
	$(PYTHON) tests/integration/browser_sessions.py
	$(PYTHON) tests/integration/browser_oidc.py

test-chart:
	helm lint charts/uplink --strict
	$(PYTHON) tests/integration/chart.py

run:
	$(PYTHON) -m uplink

.PHONY: check test-postgres test-recovery
check: test test-chart test-browser

test-postgres:
	$(PYTHON) tests/integration/integration.py

test-recovery:
	bash tests/integration/recovery.sh

.PHONY: security
security:
	bash scripts/security-check.sh
