import json, pathlib, time, urllib.request, urllib.error

env = dict(
    line.split("=", 1) for line in
    pathlib.Path(".env").read_text(encoding="utf-8").splitlines() if "=" in line
)
key = env["LITELLM_MASTER_KEY"]

payload = {
    "model": "support-external",
    "messages": [
        {"role": "system", "content": "Отвечай одним словом: delivery, refund или payment."},
        {"role": "user", "content": "Когда курьер привезёт заказ?"},
    ],
    "max_tokens": 300,
}

req = urllib.request.Request(
    "http://127.0.0.1:4000/v1/chat/completions",
    data=json.dumps(payload).encode("utf-8"),
    headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    },
)
started = time.perf_counter()
try:
    with urllib.request.urlopen(req, timeout=120) as r:
        status = r.status
        body = r.read().decode("utf-8")
except urllib.error.HTTPError as e:
    status = e.code
    body = e.read().decode("utf-8")
elapsed = time.perf_counter() - started

print("HTTP", status, f"| {elapsed:.2f} с")
data = json.loads(body)
if status == 200:
    print("model:", data.get("model"))
    print("text:", data["choices"][0]["message"]["content"].strip())
    print("finish_reason:", data["choices"][0].get("finish_reason"))
    print("usage:", data.get("usage"))
else:
    print(body[:600])
