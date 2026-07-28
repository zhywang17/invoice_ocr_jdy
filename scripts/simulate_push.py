"""本地调试：模拟简道云数据推送（data_create）。

用法：.venv/bin/python scripts/simulate_push.py <服务地址> <secret> <文件URL> [文件名]
示例：.venv/bin/python scripts/simulate_push.py http://127.0.0.1:8000 s3cret https://example.com/a.pdf 发票.pdf
"""

import json
import sys
import urllib.request

FIELD_MAP_HINT = "注意：file/status 字段的 widget ID 需与服务 field_map.json 一致，默认用占位值 _widget_file"


def main() -> None:
    base, secret, file_url = sys.argv[1], sys.argv[2], sys.argv[3]
    name = sys.argv[4] if len(sys.argv) > 4 else "invoice.pdf"
    payload = {
        "op": "data_create",
        "opTime": 1753000000000,
        "data": {
            "_id": "local-test-001",
            "_widget_file": [
                {
                    "name": name,
                    "size": 12345,
                    "mime": "application/pdf",
                    "url": file_url,
                }
            ],
            "_widget_status": "待识别",
        },
    }
    req = urllib.request.Request(
        f"{base.rstrip('/')}/webhook/jdy/{secret}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as resp:
        print(resp.status, resp.read().decode("utf-8"))


if __name__ == "__main__":
    if len(sys.argv) < 4:
        print(__doc__)
        sys.exit(1)
    main()
