"""Write sbom.cdx.json (CycloneDX 1.6). `--check` fails if the saved file is not correct for this code."""

import base64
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
    } for path in sorted((ROOT / "safereach").rglob("*.py"), key=Path.as_posix)]
    lock = json.loads((ROOT / "replica/package-lock.json").read_text("utf-8"))["packages"]
    npm = [{
        "type": "library", "bom-ref": "npm:" + key.rsplit("node_modules/", 1)[1], "scope": "optional",
        "name": key.rsplit("node_modules/", 1)[1], "version": value["version"],
        "purl": "pkg:npm/" + key.rsplit("node_modules/", 1)[1].replace("@", "%40") + "@" + value["version"],
        "hashes": [{"alg": "SHA-512", "content": base64.b64decode(value["integrity"].removeprefix("sha512-")).hex()}],
        "licenses": [{"expression": value["license"]}],
    } for key, value in lock.items() if key]
    extension = [{
        "type": "file", "bom-ref": path.relative_to(ROOT).as_posix(), "name": path.relative_to(ROOT).as_posix(),
        "hashes": [{"alg": "SHA-256", "content": hashlib.sha256(path.read_bytes()).hexdigest()}],
    } for path in sorted((ROOT / "replica/extension").rglob("*"), key=Path.as_posix) if path.is_file()]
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
        *npm,
        {"type": "application", "bom-ref": "opencli-extension", "name": "OpenCLI browser extension", "version": "1.0.27",
         "scope": "optional", "licenses": [{"license": {"id": "Apache-2.0"}}], "components": extension,
         "properties": _props(role="replica method only; copied from the OpenCLI v2.0.3 source")},
        {"type": "platform", "bom-ref": "nodejs", "name": "Node.js", "version": ">=20.18.1", "scope": "optional",
         "licenses": [{"license": {"id": "MIT"}}], "description": "Replica method only. The user installs it."},
        {"type": "application", "bom-ref": "gh", "name": "GitHub CLI", "scope": "optional",
         "licenses": [{"license": {"id": "MIT"}}], "description": "Replica method for GitHub only. The user installs it."},
        {"type": "library", "bom-ref": "agent-reach", "name": "agent-reach", "version": "1.6.3", "scope": "excluded",
         "licenses": [{"license": {"id": "MIT"}}], "purl": "pkg:github/panniantong/agent-reach@v1.6.3",
         "properties": _props(role="source of the replica design and result format; not installed")},
        *({"type": "application", "bom-ref": f"action:{name}", "name": name, "version": sha, "scope": "excluded",
           "purl": f"pkg:github/{name}@{sha}", "properties": _props(role="CI only")} for name, sha in actions),
    ]
    bom = {
        "$schema": "http://cyclonedx.org/schema/bom-1.6.schema.json", "bomFormat": "CycloneDX", "specVersion": "1.6",
        "version": 1,
        "metadata": {"component": {"type": "application", "bom-ref": "safereach", "name": "safereach",
                                   "version": __version__, "components": files}},
        "components": parts,
        "dependencies": [{"ref": "safereach", "dependsOn": ["cpython", "cloakbrowser", "chrome", "nodejs", "opencli-extension",
                                                                "npm:@jackwener/opencli"]},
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
