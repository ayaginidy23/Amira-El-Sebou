"""
Prints the STRUCTURE of every API response: key names and value types only.
No numbers or text values are printed, except short label columns
(metric / period / severity ...) so the frontend can map them correctly.
Run while the backend is running on port 8000.
"""
import json
import urllib.request

BASE = "http://localhost:8000"
ENDPOINTS = ["/api/executive", "/api/pricing", "/api/customers", "/api/treasury", "/api/forecast"]

# Columns whose values are category labels (safe to show), never amounts
LABEL_KEYS = {"metric", "period", "dimension", "severity", "kind", "source",
              "model", "segment", "status", "bucket", "grain", "check_name", "method"}


def describe(value, indent=2):
    pad = " " * indent
    if isinstance(value, dict):
        for key, inner in value.items():
            size = f" [{len(inner)} items]" if isinstance(inner, list) else ""
            print(f"{pad}{key}: {type(inner).__name__}{size}")
            if isinstance(inner, (dict, list)):
                describe(inner, indent + 4)
    elif isinstance(value, list) and value:
        first = value[0]
        if isinstance(first, dict):
            cols = ", ".join(f"{k}:{type(v).__name__}" for k, v in first.items())
            print(f"{pad}row columns -> {cols}")
            for key in first:
                if key in LABEL_KEYS:
                    labels = sorted({str(row.get(key)) for row in value if isinstance(row, dict)})
                    print(f"{pad}  {key} labels: {labels[:20]}")
        else:
            print(f"{pad}list of {type(first).__name__}")


for path in ENDPOINTS:
    print(f"\n=== {path} ===")
    try:
        with urllib.request.urlopen(BASE + path, timeout=60) as res:
            describe(json.load(res))
    except Exception as exc:  # show the problem and keep going
        print(f"  ERROR: {exc}")