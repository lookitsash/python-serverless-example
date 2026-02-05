import json
import os
import requests
import boto3
from datetime import datetime, timezone


_cached_secrets = None
_sm_client = boto3.client("secretsmanager", region_name="us-east-1")


def get_secrets():
    global _cached_secrets

    if _cached_secrets:
        return _cached_secrets

    secret_arn = os.environ.get("SECRETS_ARN")

    response = _sm_client.get_secret_value(
        SecretId=secret_arn
    )

    _cached_secrets = json.loads(response["SecretString"])

    return _cached_secrets


def get_time_difference(seconds):
    seconds = int(seconds)

    intervals = (
        ("year", 31536000),
        ("month", 2592000),
        ("day", 86400),
        ("hour", 3600),
        ("minute", 60),
        ("second", 1),
    )

    for name, count in intervals:
        value = seconds // count
        if value:
            return f"{value} {name}{'s' if value > 1 else ''} ago"

    return "just now"


def uploadsOrderData(event, context):

    try:
        params = event.get("queryStringParameters") or {}

        secrets = get_secrets()

        store_url = os.environ.get("SHOPIFY_STORE_URL")
        store_access_token = secrets["SHOPIFY_ACCESS_TOKEN"]

        if params.get("store") == "patches":
            store_url = os.environ.get("PATCHES_SHOPIFY_STORE_URL")
            store_access_token = secrets["PATCHES_SHOPIFY_ACCESS_TOKEN"]

        customer_id = params.get("customer_id")
        product_id = params.get("product_id")

        gangsheet = None
        if params.get("gangsheet") is not None:
            gangsheet = params.get("gangsheet") == "true"

        if not customer_id:
            raise Exception("customer_id is required")

        start_date = "2024-08-20T00:00:00-00:00"

        api_endpoint = (
            f"https://{store_url}/admin/api/2023-01/orders.json"
            f"?status=any&customer_id={customer_id}&created_at_min={start_date}"
        )

        response = requests.get(
            api_endpoint,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Access-Token": store_access_token,
            },
        )

        response.raise_for_status()
        data = response.json()

        extracted_data = []

        for order in data.get("orders", []):
            for line_item in order.get("line_items", []):

                variant_title = line_item.get("variant_title", "")
                created_at = order.get("created_at")

                file_value = None
                width = None
                height = None

                properties = line_item.get("properties", [])

                for prop in properties:
                    if prop.get("name") == "Upload (Vector Files Preferred)":
                        file_value = prop.get("value")
                    elif prop.get("name") == "width":
                        width = prop.get("value")
                    elif prop.get("name") == "height":
                        height = prop.get("value")

                if not file_value:
                    continue

                if product_id and str(line_item.get("product_id")) != product_id:
                    continue

                if gangsheet is not None:
                    if gangsheet != ("gang" in line_item.get("name", "").lower()):
                        continue

                if "style" in variant_title.lower() and width and height:
                    variant_title = f"{width} X {height}"

                created_dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))

                seconds_diff = (
                    datetime.now(timezone.utc) - created_dt
                ).total_seconds()

                extracted_data.append({
                    "order_name": order.get("name"),
                    "variant_title": variant_title,
                    "file": file_value,
                    "order_date": created_dt.strftime("%B %d, %Y"),
                    "purchased_at": "Purchased " + get_time_difference(seconds_diff),
                    "formatted_date": int(created_dt.timestamp()),
                    "file_name": "",
                    "product_id": str(line_item.get("product_id")),
                })

        if not extracted_data:
            raise Exception("No valid orders found for this customer")

        return {
            "statusCode": 200,
            "body": json.dumps({"status": True, "data": extracted_data},indent=2),
        }

    except Exception as error:

        return {
            "statusCode": 400,
            "body": json.dumps({"status": False, "message": str(error)},indent=2),
        }
