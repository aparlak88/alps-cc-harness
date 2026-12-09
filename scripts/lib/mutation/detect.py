#!/usr/bin/env python3
"""Select a mutation profile: .harness/mutation.json override, then marker files."""
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILES_DIR = os.path.join(HERE, "profiles")
ORDER = [
    "ts-stryker", "dotnet-stryker", "kotlin-pit", "swift-muter",
    "python-mutmut", "go-mutesting", "rust-cargo-mutants",
]


def load_profiles():
    out = {}
    for name in sorted(os.listdir(PROFILES_DIR)):
        if name.endswith(".json"):
            with open(os.path.join(PROFILES_DIR, name)) as f:
                p = json.load(f)
            out[p["id"]] = p
    return out


def _matches(directory, profile):
    return any(glob.glob(os.path.join(directory, pat)) for pat in profile.get("detect", []))


def _override(workspace, profiles):
    path = os.path.join(workspace, ".harness", "mutation.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path) as f:
            ov = json.load(f)
    except (OSError, ValueError) as exc:
        return {"_error": "malformed .harness/mutation.json: %s" % exc}
    if not isinstance(ov, dict):
        return {"_error": ".harness/mutation.json must be a JSON object"}
    prof_name = ov.get("profile")
    if prof_name is not None and not isinstance(prof_name, str):
        return {"_error": ".harness/mutation.json 'profile' must be a string"}
    ov_id = ov.get("id")
    if ov_id is not None and not isinstance(ov_id, str):
        return {"_error": ".harness/mutation.json 'id' must be a string"}
    key = prof_name or ov_id or ""
    base = profiles.get(key, {})
    merged = dict(base)
    merged.update({k: v for k, v in ov.items() if k != "profile"})
    for req in ("run", "parser", "report"):
        if not isinstance(merged.get(req), str) or not merged[req].strip():
            return {"_error": ".harness/mutation.json missing or invalid required field '%s'" % req}
    merged.setdefault("id", "custom")
    merged.setdefault("check", "true")
    merged["_root"] = workspace
    merged["_source"] = "override"
    return merged


def detect(workspace):
    """Return profile dict (with _root, _source) or None."""
    profiles = load_profiles()
    ov = _override(workspace, profiles)
    if ov:
        return ov
    ordered = [profiles[i] for i in ORDER if i in profiles]
    ordered += [p for i, p in profiles.items() if i not in ORDER]
    dirs = [workspace]
    try:
        dirs += sorted(
            os.path.join(workspace, d) for d in os.listdir(workspace)
            if not d.startswith(".") and d != "node_modules"
            and os.path.isdir(os.path.join(workspace, d))
        )
    except OSError:
        pass
    for d in dirs:  # root first, then one level deep
        for p in ordered:
            if _matches(d, p):
                res = dict(p)
                res["_root"] = d
                res["_source"] = "marker"
                return res
    return None


if __name__ == "__main__":
    r = detect(os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "."))
    print(json.dumps(r))
    sys.exit(0)
