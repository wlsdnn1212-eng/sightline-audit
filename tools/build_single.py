#!/usr/bin/env python3
"""Build single.html: embed export/trace_bundle.json into viewer/template.html."""

from __future__ import annotations

import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> None:
    tpl_path = os.path.join(REPO, "viewer", "template.html")
    bundle_path = os.path.join(REPO, "export", "trace_bundle.json")
    out_path = os.path.join(REPO, "single.html")
    with open(tpl_path, encoding="utf-8") as fh:
        tpl = fh.read()
    with open(bundle_path, encoding="utf-8") as fh:
        bundle = json.load(fh)
    blob = json.dumps(bundle, ensure_ascii=False).replace("</", "<\\/")
    if "/*__BUNDLE__*/null" not in tpl:
        raise SystemExit("placeholder not found in template")
    html = tpl.replace("/*__BUNDLE__*/null", blob)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    print(f"single.html: {os.path.getsize(out_path):,} bytes "
          f"({len(blob):,} bytes of bundle, {bundle['decisions']} decisions)")


if __name__ == "__main__":
    main()
