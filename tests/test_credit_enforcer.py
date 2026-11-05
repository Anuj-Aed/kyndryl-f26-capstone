import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


TOPIC_ARN = "arn:aws:sns:us-east-1:390844784378:uat-credit-limit-enforcement"
HANDLER_PATH = (
    Path(__file__).resolve().parents[1]
    / "deploy"
    / "aws"
    / "credit_enforcer"
    / "handler.py"
)


class NotFoundException(Exception):
    pass


def load_handler():
    fake_boto3 = types.SimpleNamespace(client=Mock())

    class Config:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    fake_config = types.SimpleNamespace(Config=Config)
    environment = {
        "LIGHTSAIL_REGION": "us-east-2",
        "INSTANCE_NAME": "kyndryl-uat",
        "STATIC_IP_NAME": "kyndryl-uat-ip",
        "EXPECTED_TOPIC_ARN": TOPIC_ARN,
    }
    with patch.dict(os.environ, environment), patch.dict(
        sys.modules,
        {
            "boto3": fake_boto3,
            "botocore": types.ModuleType("botocore"),
            "botocore.config": fake_config,
        },
    ):
        spec = importlib.util.spec_from_file_location("credit_enforcer", HANDLER_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module, fake_boto3


def sns_event(topic_arn=TOPIC_ARN):
    return {"Records": [{"Sns": {"TopicArn": topic_arn}}]}


class CreditEnforcerTests(unittest.TestCase):
    def setUp(self):
        self.handler, self.fake_boto3 = load_handler()
        self.client = Mock()
        self.client.exceptions.NotFoundException = NotFoundException
        self.fake_boto3.client.return_value = self.client

    def test_handler_deletes_instance_and_releases_attached_ip(self):
        self.client.get_static_ip.side_effect = [
            {"staticIp": {"isAttached": True}},
            {"staticIp": {"isAttached": False}},
        ]

        result = self.handler.lambda_handler(sns_event(), None)

        self.assertEqual(
            result,
            {"instance": "delete-requested", "static_ip": "release-requested"},
        )
        self.client.delete_instance.assert_called_once_with(
            instanceName="kyndryl-uat", forceDeleteAddOns=True
        )
        self.client.detach_static_ip.assert_called_once_with(
            staticIpName="kyndryl-uat-ip"
        )
        self.client.release_static_ip.assert_called_once_with(
            staticIpName="kyndryl-uat-ip"
        )

    def test_missing_resources_are_successful_for_retries(self):
        self.client.delete_instance.side_effect = NotFoundException()
        self.client.get_static_ip.side_effect = NotFoundException()

        result = self.handler.lambda_handler(sns_event(), None)

        self.assertEqual(
            result,
            {"instance": "already-absent", "static_ip": "already-absent"},
        )

    def test_rejects_an_unexpected_topic(self):
        with self.assertRaisesRegex(ValueError, "unexpected topic"):
            self.handler.lambda_handler(sns_event("arn:aws:sns:us-east-1:1:wrong"), None)
        self.fake_boto3.client.assert_not_called()

    def test_unexpected_aws_error_propagates_for_sns_retry(self):
        self.client.delete_instance.side_effect = RuntimeError("service unavailable")

        with self.assertRaisesRegex(RuntimeError, "service unavailable"):
            self.handler.lambda_handler(sns_event(), None)


if __name__ == "__main__":
    unittest.main()
