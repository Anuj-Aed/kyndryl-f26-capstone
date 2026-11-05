"""Delete the UAT Lightsail resources when the AWS budget limit is reached."""

from __future__ import annotations

import logging
import os
import time
from typing import Any

import boto3
from botocore.config import Config


LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)

LIGHTSAIL_REGION = os.environ["LIGHTSAIL_REGION"]
INSTANCE_NAME = os.environ["INSTANCE_NAME"]
STATIC_IP_NAME = os.environ["STATIC_IP_NAME"]
EXPECTED_TOPIC_ARN = os.environ["EXPECTED_TOPIC_ARN"]

CLIENT_CONFIG = Config(
    retries={"total_max_attempts": 4, "mode": "standard"},
    connect_timeout=5,
    read_timeout=10,
)


def _validate_event(event: dict[str, Any]) -> None:
    records = event.get("Records")
    if not isinstance(records, list) or not records:
        raise ValueError("Expected at least one SNS record")

    for record in records:
        topic_arn = record.get("Sns", {}).get("TopicArn")
        if topic_arn != EXPECTED_TOPIC_ARN:
            raise ValueError("SNS event came from an unexpected topic")


def _delete_instance(client: Any) -> str:
    try:
        client.delete_instance(instanceName=INSTANCE_NAME, forceDeleteAddOns=True)
        return "delete-requested"
    except client.exceptions.NotFoundException:
        return "already-absent"


def _release_static_ip(client: Any) -> str:
    try:
        static_ip = client.get_static_ip(staticIpName=STATIC_IP_NAME)["staticIp"]
    except client.exceptions.NotFoundException:
        return "already-absent"

    if static_ip.get("isAttached"):
        client.detach_static_ip(staticIpName=STATIC_IP_NAME)

    for _ in range(10):
        try:
            static_ip = client.get_static_ip(staticIpName=STATIC_IP_NAME)["staticIp"]
        except client.exceptions.NotFoundException:
            return "already-absent"
        if not static_ip.get("isAttached"):
            client.release_static_ip(staticIpName=STATIC_IP_NAME)
            return "release-requested"
        time.sleep(2)

    raise TimeoutError("Static IP did not detach within 20 seconds")


def enforce_credit_limit(client: Any) -> dict[str, str]:
    """Delete the instance first, then clean up its separately billed static IP."""
    instance_result = _delete_instance(client)
    static_ip_result = _release_static_ip(client)
    return {"instance": instance_result, "static_ip": static_ip_result}


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, str]:
    _validate_event(event)
    client = boto3.client(
        "lightsail",
        region_name=LIGHTSAIL_REGION,
        config=CLIENT_CONFIG,
    )
    result = enforce_credit_limit(client)
    LOGGER.info("UAT credit-limit enforcement completed: %s", result)
    return result
