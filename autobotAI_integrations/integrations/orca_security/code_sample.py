# Orca Security — Python SDK / REST API code sample
# Credentials (base_url + Authorization: Token header) are injected automatically via
# clients["orca_security"] (requests.Session) or generate_rest_api_creds().


def executor(context):
    params = context.get("params", {})
    client = (context.get("clients") or {}).get("orca_security")

    try:
        limit = int(params.get("limit", 20))
        payload = {
            "query": {"models": ["Alert"], "type": "object_set"},
            "limit": limit,
        }

        if client is not None:
            resp = client.post(
                f"{client.base_url}/api/serving-layer/query",
                json=payload,
                timeout=20,
            )
            resp.raise_for_status()
            return [resp.json()]

        # Fallback descriptor for REST API executor
        return [
            {
                "status": "ok",
                "endpoint": "/api/serving-layer/query",
                "method": "POST",
                "body": payload,
            }
        ]

    except Exception as e:
        return [{"status": "error", "error": str(e)}]
