REGISTRY ?= local
VERSION ?= 0.6.0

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
