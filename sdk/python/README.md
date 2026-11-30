# warrant-sdk (Python)

```python
from warrant import Warrant, verify_receipt_offline

client = Warrant("https://api.example.com", api_key="wrt_...")
client.upload_document("aml-policy.pdf", acl_groups=["compliance-team"])

answer = client.ask("When must a suspicious activity report be filed?")
print(answer["answer"], answer["verification"]["status"])

# Anyone can check a receipt with only the published public keys:
keys = client.public_keys()
assert verify_receipt_offline(answer["receipt"], keys)
```

For browsers and agents, mint a per-user token on your server and hand that out instead of the API key:

```python
token = client.create_user_token(subject="user-42", groups=["compliance-team"])["token"]
user_client = Warrant("https://api.example.com", token=token)
```

Verify webhooks with `warrant.verify_webhook(secret, raw_body, request.headers["Warrant-Signature"])`.
