import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
import yaml
from conftest import REPO, load_module

promote_canary = load_module(".github/scripts/promote_canary.py", "promote_canary_under_test")
CLF, GEN = promote_canary.CLASSIFIER, promote_canary.GENERATOR
GOOD_CLF = {"f1_macro": 0.8, "f1_formal": 0.8, "f1_friendly": 0.8, "f1_neutral": 0.8}
GOOD_GEN = {"last_eval_loss": 1.5}


@pytest.fixture
def server():
    """MLflow's alias routes: GET, POST and DELETE only (PATCH gets a 501, as nothing handles it)."""
    aliases = {(CLF, "canary"): "2", (GEN, "canary"): "2", (CLF, "prod"): "1", (GEN, "prod"): "1"}
    metrics = {f"{CLF}-2": dict(GOOD_CLF), f"{GEN}-2": dict(GOOD_GEN)}
    refuse = set()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, code, body):
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def body(self):
            return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

        def do_GET(self):
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path.endswith("/runs/get"):
                items = [{"key": k, "value": v} for k, v in metrics[query["run_id"]].items()]
                return self.reply(200, {"run": {"data": {"metrics": items}}})
            version = aliases.get((query["name"], query["alias"]))
            if version is None:
                return self.reply(400, {"error_code": "INVALID_PARAMETER_VALUE"})
            self.reply(200, {"model_version": {"version": version, "run_id": f"{query['name']}-{version}"}})

        def do_POST(self):
            b = self.body()
            if (b["name"], b["version"]) in refuse:
                return self.reply(500, {})
            aliases[b["name"], b["alias"]] = b["version"]
            self.reply(200, {})

        def do_DELETE(self):
            b = self.body()
            aliases.pop((b["name"], b["alias"]), None)
            self.reply(200, {})

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    httpd.aliases, httpd.metrics, httpd.refuse = aliases, metrics, refuse
    httpd.prod = lambda: (aliases.get((CLF, "prod")), aliases.get((GEN, "prod")))
    yield httpd
    httpd.shutdown()


@pytest.fixture
def run(server, monkeypatch, tmp_path):
    output = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr("sys.argv", ["promote", "--mlflow-url", f"http://127.0.0.1:{server.server_port}"])

    def call():
        output.write_text("")
        return promote_canary.main(), output.read_text().strip()

    return call


def test_promotes_both_models(server, run):
    assert run() == (0, "promoted=true")
    assert server.prod() == ("2", "2")


@pytest.mark.parametrize(
    "model,change",
    [
        (CLF, {"f1_macro": 0.69}),
        (CLF, {"f1_neutral": 0.0}),  # used to count as 1.0
        (CLF, {"f1_friendly": None}),
        (CLF, {"f1_macro": float("nan")}),
        (GEN, {"last_eval_loss": 3.1}),
        (GEN, {"last_eval_loss": None}),
    ],
)
def test_failed_gate_leaves_prod_alone(server, run, model, change):
    metrics = server.metrics[f"{model}-2"]
    for key, value in change.items():
        metrics.pop(key) if value is None else metrics.update({key: value})
    assert run() == (0, "promoted=false")
    assert server.prod() == ("1", "1")


def test_train_loss_is_used_when_there_is_no_eval_loss(server, run):
    server.metrics[f"{GEN}-2"] = {"last_train_loss": 1.0}
    assert run() == (0, "promoted=true")


def test_partial_failure_restores_the_first_model(server, run):
    server.refuse.add((GEN, "2"))
    assert run() == (1, "")
    assert server.prod() == ("1", "1")


def test_missing_canary_is_an_error(server, run):
    del server.aliases[GEN, "canary"]
    assert run() == (1, "")
    assert server.prod() == ("1", "1")


def test_register_job_leaves_prod_to_the_promotion_step():
    job = yaml.safe_load((REPO / "k8s/training/register-bundle/job.yaml").read_text(encoding="utf-8"))
    args = job["spec"]["template"]["spec"]["containers"][0]["args"][0].split()
    assert "--aliases=canary" in args and "--bootstrap-aliases=prod" in args


def test_workflow_restarts_prod_only_after_promotion():
    workflow = yaml.safe_load((REPO / ".github/workflows/retrain-on-trigger.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["check-and-retrain"]["steps"]
    names = [s.get("name", "") for s in steps]
    order = [next(i for i, n in enumerate(names) if n.startswith(p)) for p in ("Canary smoke", "Promote canary", "Rollout prod", "Mark trigger")]
    assert order == sorted(order)
    assert steps[order[2]]["if"] == "steps.promote.outputs.promoted == 'true'"
    assert steps[order[1]]["id"] == "promote"
