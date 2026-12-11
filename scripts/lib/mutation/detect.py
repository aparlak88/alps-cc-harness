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


def _subdirs(workspace):
    """Immediate, non-hidden sub-directories (one level deep), sorted."""
    try:
        return sorted(
            os.path.join(workspace, d) for d in os.listdir(workspace)
            if not d.startswith(".") and d != "node_modules"
            and os.path.isdir(os.path.join(workspace, d))
        )
    except OSError:
        return []


def _ambiguous_error(workspace, profile_id, dirs):
    names = ", ".join(os.path.relpath(d, workspace) for d in dirs)
    return {"_error": "profile %s matches multiple directories (%s); "
                      "set \"root\" in .harness/mutation.json to choose one" % (profile_id, names)}


def _locate_root(workspace, profile):
    """Directory where `profile` matches: workspace root first, else the single matching
    sub-directory. Returns (dir|None, error_dict|None); several sub-directories -> error."""
    if _matches(workspace, profile):
        return workspace, None
    hits = [d for d in _subdirs(workspace) if _matches(d, profile)]
    if len(hits) > 1:
        return None, _ambiguous_error(workspace, profile.get("id", "custom"), hits)
    return (hits[0] if hits else None), None


def _override_root(workspace, merged):
    """Resolve the working directory of an override: explicit `root`, else marker lookup."""
    root = merged.get("root")
    if root is not None:
        if not isinstance(root, str) or not root.strip():
            return None, {"_error": ".harness/mutation.json 'root' must be a non-empty string"}
        if os.path.isabs(root):
            return None, {"_error": ".harness/mutation.json 'root' must be relative to the repo root"}
        target = os.path.abspath(os.path.join(workspace, root))
        ws_abs = os.path.abspath(workspace)
        if target == ws_abs:
            return workspace, None
        if not target.startswith(ws_abs + os.sep):
            return None, {"_error": ".harness/mutation.json 'root' escapes the repo root: %s" % root}
        if not os.path.isdir(target):
            return None, {"_error": ".harness/mutation.json 'root' is not a directory: %s" % root}
        return target, None
    if isinstance(merged.get("detect"), list) and merged["detect"]:
        found, err = _locate_root(workspace, merged)
        if err:
            return None, err
        if found:
            return found, None
    return workspace, None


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
    root, err = _override_root(workspace, merged)
    if err:
        return err
    merged["_root"] = root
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
    # Workspace root wins; otherwise the first sub-directory (alphabetical) with any marker.
    # Different profiles in different sub-directories keep that "first wins" behaviour
    # (run.py reports the other languages' files as uncovered); the SAME profile in
    # several sub-directories is ambiguous and is an explicit error.
    for d in [workspace] + _subdirs(workspace):
        for p in ordered:
            if _matches(d, p):
                if d != workspace:
                    hits = [x for x in _subdirs(workspace) if _matches(x, p)]
                    if len(hits) > 1:
                        return _ambiguous_error(workspace, p["id"], hits)
                res = dict(p)
                res["_root"] = d
                res["_source"] = "marker"
                return res
    return None


if __name__ == "__main__":
    r = detect(os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "."))
    print(json.dumps(r))
    sys.exit(0)
