import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def load_module(relative_path: str, name: str):
    """Import a script by path; the services are not packages and several share file names."""
    spec = importlib.util.spec_from_file_location(name, REPO / relative_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class FakeS3:
    """In-memory stand-in for the few S3 calls the pipeline makes."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.reads: list[str] = []

    def put_json(self, key, value):
        self.objects[key] = json.dumps(value).encode()

    def get_json(self, key):
        return json.loads(self.objects[key])

    def keys(self, prefix):
        return sorted(k for k in self.objects if k.startswith(prefix))

    def put_object(self, Bucket, Key, Body, **_):
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        import io

        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        self.reads.append(Key)
        return {"Body": io.BytesIO(self.objects[Key])}

    def get_paginator(self, _):
        store = self

        class Paginator:
            def paginate(self, Bucket, Prefix):
                yield {"Contents": [{"Key": k} for k in store.keys(Prefix)]}

        return Paginator()


@pytest.fixture
def fake_s3():
    return FakeS3()
