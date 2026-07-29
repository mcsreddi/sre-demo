CLUSTER := aegis
NS      := aegis

.PHONY: help cluster observability slo deploy chaos-bad-deploy chaos-latency chaos-pod-kill watch demo experiment-batch clean
help:
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}'

cluster: ## Create kind cluster + namespace
	kind create cluster --name $(CLUSTER) || true
	kubectl apply -f deploy/k8s/namespace.yaml

observability: ## Install Prometheus, Grafana, Loki, Tempo, Alertmanager
	helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
	helm repo add grafana https://grafana.github.io/helm-charts
	helm repo update
	helm upgrade --install kps prometheus-community/kube-prometheus-stack -n $(NS) --create-namespace
	helm upgrade --install loki grafana/loki-stack -n $(NS)
	helm upgrade --install tempo grafana/tempo -n $(NS)

slo: ## Apply SLO + burn-rate alert rules
	kubectl apply -f deploy/observability/prometheus-rules.yaml
	kubectl apply -f deploy/observability/alertmanager.yaml
	# Optional: install Pyrra and apply slo/slo.yaml

deploy: ## Build + deploy demo app and the Aegis agent
	docker build -t aegis/app:dev ./app
	docker build -t aegis/agent:dev ./agent
	kind load docker-image aegis/app:dev --name $(CLUSTER)
	kind load docker-image aegis/agent:dev --name $(CLUSTER)
	kubectl apply -f deploy/k8s/agent-rbac.yaml
	kubectl create secret generic aegis-llm -n $(NS) \
		--from-literal=ANTHROPIC_API_KEY=$$ANTHROPIC_API_KEY --dry-run=client -o yaml | kubectl apply -f -
	kubectl apply -f deploy/k8s/app.yaml
	kubectl apply -f deploy/k8s/agent.yaml

chaos-bad-deploy: ## Ship a broken revision (rollback scenario)
	kubectl apply -f deploy/chaos/bad-deploy.yaml

chaos-latency: ## Inject latency (circuit-breaker scenario)
	kubectl apply -f deploy/chaos/latency.yaml

chaos-pod-kill: ## Kill pods repeatedly
	kubectl apply -f deploy/chaos/pod-kill.yaml

watch: ## Tail the agent's decision log
	kubectl logs -n $(NS) -l app=aegis-agent -f

demo: deploy chaos-bad-deploy watch ## Full bad-deploy demo (record this)

experiment-batch: ## Run the chaos scenarios N times and collect metrics
	python3 agent/experiment.py --runs 25

clean: ## Tear down the cluster
	kind delete cluster --name $(CLUSTER)
