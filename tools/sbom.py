"""Write sbom.cdx.json (CycloneDX 1.6). `--check` fails if the saved file is not correct for this code."""

import hashlib
import json
import re
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from safereach import __version__, engine  # noqa: E402

OUT = ROOT / "sbom.cdx.json"


def _props(**values):
    return [{"name": f"safereach:{k}", "value": v} for k, v in values.items()]


def build() -> dict:
    files = [{
        "type": "file", "bom-ref": path.relative_to(ROOT).as_posix(), "name": path.relative_to(ROOT).as_posix(),
        "hashes": [{"alg": "SHA-256", "content": hashlib.sha256(path.read_bytes()).hexdigest()}],
    } for path in sorted((ROOT / "safereach").rglob("*.py"))]
    chromium = engine.CLOAK_VERSION.rsplit(".", 1)[0]
    workflow = (ROOT / ".github/workflows/ci.yml").read_text("utf-8")
    actions = sorted(set(re.findall(r"uses: (\S+)@([0-9a-f]{40})", workflow)))
    parts = [
        {"type": "platform", "bom-ref": "cpython", "name": "CPython", "version": ">=3.11",
         "licenses": [{"license": {"id": "PSF-2.0"}}], "description": "The user installs it. Only its standard library is used."},
        {"type": "application", "bom-ref": "cloakbrowser", "name": "CloakBrowser", "version": engine.CLOAK_VERSION,
         "supplier": {"name": "CloakHQ"}, "scope": "required",
         "hashes": [{"alg": "SHA-256", "content": engine.CLOAK_SHA256}],
         "licenses": [{"license": {"name": "CloakBrowser Binary License 1.3",
                                   "url": "https://github.com/CloakHQ/CloakBrowser/blob/main/BINARY-LICENSE.md"}}],
         "externalReferences": [{"type": "distribution", "url": engine.CLOAK_URL}],
         "properties": _props(source="closed: the contents cannot be fully examined", role="default browser")},
        {"type": "application", "bom-ref": "chromium", "name": "Chromium (in CloakBrowser)", "version": chromium,
         "cpe": f"cpe:2.3:a:google:chrome:{chromium}:*:*:*:*:*:*:*", "scope": "required",
         "licenses": [{"license": {"id": "BSD-3-Clause"}}],
         "description": "Base version. The CPE lets a scanner report the known vulnerabilities of this version."},
        {"type": "application", "bom-ref": "chrome", "name": "Google Chrome", "supplier": {"name": "Google"},
         "scope": "optional", "description": "Alternative browser. The user installs it and it updates itself."},
        {"type": "library", "bom-ref": "opencli", "name": "@jackwener/opencli", "version": "2.0.3",
         "purl": "pkg:npm/%40jackwener/opencli@2.0.3", "scope": "excluded",
         "licenses": [{"license": {"id": "Apache-2.0"}}],
         "properties": _props(role="source of adapted logic in safereach/sites; not installed")},
        *({"type": "application", "bom-ref": f"action:{name}", "name": name, "version": sha, "scope": "excluded",
           "purl": f"pkg:github/{name}@{sha}", "properties": _props(role="CI only")} for name, sha in actions),
    ]
    bom = {
        "$schema": "http://cyclonedx.org/schema/bom-1.6.schema.json", "bomFormat": "CycloneDX", "specVersion": "1.6",
        "version": 1,
        "metadata": {"component": {"type": "application", "bom-ref": "safereach", "name": "safereach",
                                   "version": __version__, "components": files}},
        "components": parts,
        "dependencies": [{"ref": "safereach", "dependsOn": ["cpython", "cloakbrowser", "chrome"]},
                         {"ref": "cloakbrowser", "dependsOn": ["chromium"]}],
    }
    bom["serialNumber"] = uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(bom, sort_keys=True)).urn
    return bom


if __name__ == "__main__":
    text = json.dumps(build(), indent=2) + "\n"
    if "--check" in sys.argv:
        if not OUT.is_file() or OUT.read_text("utf-8") != text:
            raise SystemExit("sbom.cdx.json is old. Run: python tools/sbom.py")
        print("SBOM is correct")
    else:
        OUT.write_text(text, "utf-8", newline="\n")
        print(f"Wrote {OUT.name}")
