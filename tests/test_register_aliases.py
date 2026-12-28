import pytest
from conftest import load_module
from mlflow.exceptions import MlflowException
from mlflow.protos.databricks_pb2 import INTERNAL_ERROR, INVALID_PARAMETER_VALUE, RESOURCE_DOES_NOT_EXIST

register = load_module(
    "k8s/training/register-bundle/scripts/register_and_alias_latest.py", "register_under_test"
)


class FakeClient:
    def __init__(self, aliases=None, missing_code=INVALID_PARAMETER_VALUE):
        self.aliases, self.missing_code, self.version = dict(aliases or {}), missing_code, 6

    def create_registered_model(self, name):
        pass

    def create_model_version(self, name, source, run_id):
        self.version += 1
        return type("V", (), {"version": self.version, "status": "READY"})

    def get_model_version(self, name, version):
        return type("V", (), {"status": "READY"})

    def set_registered_model_alias(self, name, alias, version):
        self.aliases[alias] = version

    def get_model_version_by_alias(self, name, alias):
        if alias not in self.aliases:
            raise MlflowException("missing", error_code=self.missing_code)


def run(client):
    register._register_and_alias(
        client, model_name="m", run_id="r", artifact_path="model", aliases=["canary"], bootstrap_aliases=["prod"]
    )
    return client.aliases


@pytest.mark.parametrize("code", [INVALID_PARAMETER_VALUE, RESOURCE_DOES_NOT_EXIST])
def test_first_registration_sets_prod(code):
    assert run(FakeClient(missing_code=code)) == {"canary": "7", "prod": "7"}


def test_later_registrations_move_only_canary():
    assert run(FakeClient({"canary": "6", "prod": "6"})) == {"canary": "7", "prod": "6"}


def test_registry_errors_are_not_mistaken_for_a_missing_alias():
    with pytest.raises(MlflowException):
        run(FakeClient(missing_code=INTERNAL_ERROR))
