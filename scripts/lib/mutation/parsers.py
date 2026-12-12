#!/usr/bin/env python3
"""Normalize mutation tool reports to
{score, killed, survived:[{file,line,mutator}], timeout, tool, mode} or {error}."""
import json
import re
import xml.etree.ElementTree as ET


def _result(tool, killed, survived, timeout, allow_empty=False, per_file=None):
    total = killed + timeout + len(survived)
    if total == 0:
        if allow_empty:
            return {"no_mutants": True, "score": None, "killed": 0, "survived": [],
                    "timeout": 0, "tool": tool, "mode": "tool"}
        return {"error": "report contains no mutants", "tool": tool}
    score = round(100.0 * (killed + timeout) / total, 2)
    if score == int(score):
        score = int(score)
    out = {"score": score, "killed": killed, "survived": survived,
           "timeout": timeout, "tool": tool, "mode": "tool"}
    if per_file is not None:
        out["per_file"] = per_file
    return out


def parse_stryker(text):
    try:
        data = json.loads(text)
        files = data["files"]
        killed = timeout = bad_statuses = 0
        survived = []
        per_file = {}  # report file name -> counts (v1.0.6: basis of incremental re-approval)
        for fname, fdata in files.items():
            pf = per_file.setdefault(fname, {"killed": 0, "timeout": 0, "survived": 0, "noCoverage": 0,
                                             "survivedMutants": []})
            for m in fdata.get("mutants", []):
                st = m.get("status")
                if st == "Killed":
                    killed += 1
                    pf["killed"] += 1
                elif st == "Timeout":
                    timeout += 1
                    pf["timeout"] += 1
                elif st in ("Survived", "NoCoverage"):
                    item = {"file": fname,
                            "line": m["location"]["start"]["line"],
                            "mutator": m.get("mutatorName", "unknown")}
                    survived.append(item)
                    pf["survived"] += 1
                    mut = {"line": item["line"], "mutator": item["mutator"]}
                    if st == "NoCoverage":
                        pf["noCoverage"] += 1
                        mut["noCoverage"] = True
                    pf["survivedMutants"].append(mut)
                elif st not in ("CompileError", "Ignored"):
                    bad_statuses += 1
        return _result("stryker", killed, survived, timeout, allow_empty=(bad_statuses == 0),
                       per_file=per_file)
    except Exception as e:  # noqa: BLE001 - never crash on bad input
        return {"error": "malformed stryker report: %s" % e, "tool": "stryker"}


def _normalize_py_module(cf_norm):
    """Normalize a relative source path to the dotted module name mutmut emits (strip src. and .__init__)."""
    mod = cf_norm.rsplit(".", 1)[0].replace("/", ".")
    if mod.startswith("src."):
        mod = mod[4:]
    if mod.endswith(".__init__"):
        mod = mod[:-9]
    return mod


def _matches_changed_files(candidate, changed_files):
    """Return True if *candidate* (path, basename, or dotted module/mutant name) matches any entry in *changed_files*."""
    if changed_files is None:
        return True
    cand = str(candidate or "").replace("\\", "/").strip()
    if not cand:
        return False
    cand_norm = cand.lstrip("./")
    cand_parts = cand.split(".")
    cand_mod_parts = cand_parts[:-1] if len(cand_parts) >= 2 else cand_parts
    cand_mod = ".".join(cand_mod_parts)
    for cf in changed_files:
        cf_norm = str(cf).replace("\\", "/").lstrip("./")
        if not cf_norm:
            continue
        cf_base = cf_norm.rsplit("/", 1)[-1]
        cf_stem = cf_base.rsplit(".", 1)[0]
        cf_mod_raw = cf_norm.rsplit(".", 1)[0].replace("/", ".")
        cf_mod_py = _normalize_py_module(cf_norm)
        if (
            cand_norm == cf_norm
            or cand_norm.endswith("/" + cf_norm)
            or cf_norm.endswith("/" + cand_norm)
        ):
            return True
        if "/" not in cand:
            if "." in cand and cand == cf_base:
                return True
            if cand in (cf_mod_raw, cf_mod_py) or cand_mod in (cf_mod_raw, cf_mod_py):
                return True
            if len(cand_parts) == 1 and "/" not in cf_norm and cand == cf_stem:
                return True
    return False


def parse_pit(text, changed_files=None):
    try:
        root = ET.fromstring(text)
        if root.tag != "mutations":
            raise ValueError("root element is %s" % root.tag)
        killed = timeout = bad_statuses = 0
        filtered_same_basename = False
        changed_basenames = {
            str(cf).replace("\\", "/").rsplit("/", 1)[-1]
            for cf in (changed_files or [])
        }
        survived = []
        for m in root.findall("mutation"):
            src = m.findtext("sourceFile", "")
            mut_cls = (m.findtext("mutatedClass", "") or "").split("$", 1)[0]
            if mut_cls and "." in mut_cls and src:
                pkg_path = mut_cls.rsplit(".", 1)[0].replace(".", "/")
                pit_cand = "%s/%s" % (pkg_path, src)
            else:
                pit_cand = src
            if not _matches_changed_files(pit_cand, changed_files):
                if src and src in changed_basenames:
                    filtered_same_basename = True
                continue
            st = (m.get("status") or "").upper()
            if st == "KILLED":
                killed += 1
            elif st == "TIMED_OUT":
                timeout += 1
            elif st in ("SURVIVED", "NO_COVERAGE"):
                survived.append({"file": src,
                                 "line": int(m.findtext("lineNumber", "0")),
                                 "mutator": (m.findtext("mutator", "") or "").split(".")[-1]})
            elif st != "NON_VIABLE":
                bad_statuses += 1
        allow_empty = (bad_statuses == 0 and not filtered_same_basename)
        return _result("pit", killed, survived, timeout, allow_empty=allow_empty)
    except Exception as e:  # noqa: BLE001
        return {"error": "malformed pit report: %s" % e, "tool": "pit"}


def parse_muter(text):
    try:
        data = json.loads(text)
        killed = timeout = bad_outcomes = 0
        survived = []
        for fr in data["fileReports"]:
            for op in fr.get("appliedMutationOperators", []):
                out = op.get("testSuiteOutcome")
                mp = op.get("mutationPoint", {})
                if out in ("failed", "killed"):
                    killed += 1
                elif out == "passed":
                    survived.append({"file": mp.get("filePath", fr.get("fileName", "")),
                                     "line": mp["position"]["line"],
                                     "mutator": mp.get("mutationOperatorId") or op.get("mutationOperatorId", "unknown")})
                elif out in ("runtimeError", "timeout"):
                    timeout += 1
                elif out != "buildError":
                    bad_outcomes += 1
        return _result("muter", killed, survived, timeout, allow_empty=(bad_outcomes == 0))
    except Exception as e:  # noqa: BLE001
        return {"error": "malformed muter report: %s" % e, "tool": "muter"}


def parse_llm(text_or_obj):
    """Agent-provided {killed:int|list, survived:[{file,line,mutator}|...]}."""
    try:
        data = json.loads(text_or_obj) if isinstance(text_or_obj, str) else text_or_obj
        if not isinstance(data, dict):
            raise ValueError("expected JSON object")
        k = data["killed"]
        if isinstance(k, bool):
            raise ValueError("killed must be an integer or list")
        killed = len(k) if isinstance(k, list) else int(k)
        if killed < 0:
            return {"error": "llm report killed count must be >= 0", "tool": "llm"}
        raw_survived = data.get("survived", [])
        if not isinstance(raw_survived, list):
            raise ValueError("survived must be a list")
        survived = []
        for s in raw_survived:
            s = s if isinstance(s, dict) else {"mutator": str(s)}
            survived.append({"file": s.get("file", ""), "line": int(s.get("line", 0)),
                             "mutator": s.get("mutator", "llm")})
        total = killed + len(survived)
        if 0 < total < 5:
            return {"error": "llm report requires at least 5 mutants (got %d)" % total, "tool": "llm"}
        r = _result("llm", killed, survived, 0)
        if "score" in r:
            r["mode"] = "llm"
        return r
    except Exception as e:  # noqa: BLE001
        return {"error": "malformed llm report: %s" % e, "tool": "llm"}


def _parse_mutmut_text(text, changed_files=None):
    """Parse plain-text `mutmut results` output (v2 section style or v3 status lines)."""
    killed = timeout = 0
    survived = []
    section = None
    saw_mutmut_header = False
    saw_any_mutant = False
    v3_re = re.compile(r"^([\w.\-/]+):\s*(killed|survived|timeout|suspicious|no tests)\s*$", re.IGNORECASE)
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m3 = v3_re.match(line)
        if m3:
            saw_any_mutant = True
            name, st = m3.group(1), m3.group(2).lower()
            if not _matches_changed_files(name, changed_files):
                continue
            if st == "killed":
                killed += 1
            elif st == "timeout":
                timeout += 1
            else:
                survived.append({"file": name.split(".")[0], "line": 0, "mutator": name})
            continue
        low = line.lower()
        if low.startswith("survived") or low.startswith("suspicious") or low.startswith("no tests"):
            section = "survived"
            saw_mutmut_header = True
            continue
        if low.startswith("killed"):
            section = "killed"
            saw_mutmut_header = True
            continue
        if low.startswith("timeout"):
            section = "timeout"
            saw_mutmut_header = True
            continue
        if low.startswith("to apply") or low == "0/0" or "0 mutants" in low:
            saw_mutmut_header = True
            continue
        if low.startswith("----"):
            continue
        if section in ("survived", "killed", "timeout") and ":" in line:
            saw_any_mutant = True
            fname, ids_part = line.split(":", 1)
            fname_clean = fname.strip()
            if not _matches_changed_files(fname_clean, changed_files):
                continue
            ids = [tok.strip() for tok in ids_part.split(",") if tok.strip()]
            for tok in ids:
                if section == "killed":
                    killed += 1
                elif section == "timeout":
                    timeout += 1
                else:
                    survived.append({"file": fname_clean, "line": 0, "mutator": "mutmut#%s" % tok})
    allow_empty = (saw_mutmut_header and not saw_any_mutant)
    return _result("mutmut", killed, survived, timeout, allow_empty=allow_empty)


def parse_mutmut(text, changed_files=None):
    try:
        stripped = text.strip() if isinstance(text, str) else ""
        if stripped and not stripped.startswith("{"):
            return _parse_mutmut_text(stripped, changed_files=changed_files)
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("expected JSON object")
        killed = timeout = 0
        survived = []
        if "mutants" in data:
            if not isinstance(data["mutants"], list):
                raise ValueError("mutants must be a list")
            for m in data["mutants"]:
                if not isinstance(m, dict):
                    raise ValueError("mutant entry must be an object")
                mfile = str(m.get("file") or m.get("filename") or "")
                if not _matches_changed_files(mfile, changed_files):
                    continue
                st = str(m.get("status") or "").lower()
                if st == "killed":
                    killed += 1
                elif st == "timeout":
                    timeout += 1
                elif st in ("survived", "suspicious"):
                    survived.append({
                        "file": mfile,
                        "line": int(m.get("line") or m.get("line_number") or 0),
                        "mutator": str(m.get("mutator") or m.get("name") or "unknown"),
                    })
        elif any(k in data for k in ("killed", "survived", "timeout")):
            k = data.get("killed", 0)
            killed = len(k) if isinstance(k, list) else int(k)
            t = data.get("timeout", 0)
            timeout = len(t) if isinstance(t, list) else int(t)
            for s in data.get("survived", []) or []:
                s = s if isinstance(s, dict) else {"mutator": str(s)}
                survived.append({
                    "file": str(s.get("file") or s.get("filename") or ""),
                    "line": int(s.get("line") or s.get("line_number") or 0),
                    "mutator": str(s.get("mutator") or s.get("name") or "unknown"),
                })
        else:
            raise ValueError("missing mutants/killed/survived keys")
        return _result("mutmut", killed, survived, timeout)
    except Exception as e:  # noqa: BLE001
        return {"error": "malformed mutmut report: %s" % e, "tool": "mutmut"}


_GO_MUTESTING_RE = re.compile(
    r'^(PASS|FAIL|TIMEOUT)\s+"([^"]+)"(?:\s+\(([^)]+)\))?'
)


_GO_HUNK_RE = re.compile(r"^@@\s+-(\d+)")
_GO_TMP_PREFIX_RE = re.compile(r"^/tmp/go-mutesting-[^/]+/")


def parse_go_mutesting(text):
    try:
        if not isinstance(text, str):
            raise ValueError("expected text")
        killed = timeout = 0
        survived = []
        last_fail = None
        for raw in text.splitlines():
            s = raw.strip()
            m = _GO_MUTESTING_RE.match(s)
            if m:
                last_fail = None
                status, target, mutator = m.group(1), m.group(2), m.group(3)
                if status == "PASS":
                    killed += 1
                elif status == "TIMEOUT":
                    timeout += 1
                elif status == "FAIL":
                    line = 0
                    fpath = _GO_TMP_PREFIX_RE.sub("", target)
                    if ":" in fpath:
                        base_path, maybe_line = fpath.rsplit(":", 1)
                        if maybe_line.isdigit():
                            fpath, line = base_path, int(maybe_line)
                    elif re.search(r"\.\d+$", fpath):
                        fpath = re.sub(r"\.\d+$", "", fpath)
                    entry = {
                        "file": fpath,
                        "line": line,
                        "mutator": mutator or "go-mutesting",
                    }
                    survived.append(entry)
                    last_fail = entry
                continue
            if last_fail is not None and last_fail["line"] == 0:
                hm = _GO_HUNK_RE.match(s)
                if hm:
                    last_fail["line"] = int(hm.group(1))
        zero_summary = bool(re.search(r"total is 0\b", text))
        return _result("go-mutesting", killed, survived, timeout, allow_empty=zero_summary)
    except Exception as e:  # noqa: BLE001
        return {"error": "malformed go-mutesting report: %s" % e, "tool": "go-mutesting"}


def parse_cargo_mutants(text):
    try:
        data = json.loads(text)
        if not isinstance(data, dict) or not isinstance(data.get("outcomes"), list):
            raise ValueError("expected object with outcomes list")
        killed = timeout = bad_outcomes = 0
        survived = []
        for oc in data["outcomes"]:
            if not isinstance(oc, dict):
                raise ValueError("outcome entry must be an object")
            scen = oc.get("scenario")
            if scen == "Baseline":
                continue
            mut = scen.get("Mutant") if isinstance(scen, dict) else None
            if not isinstance(mut, dict):
                continue
            summary = str(oc.get("summary") or "")
            if summary == "CaughtMutant":
                killed += 1
            elif summary == "Timeout":
                timeout += 1
            elif summary == "MissedMutant":
                span = mut.get("span") or {}
                start = span.get("start") or {}
                survived.append({
                    "file": str(mut.get("file") or ""),
                    "line": int(start.get("line") or 0),
                    "mutator": str(mut.get("genre") or mut.get("replacement") or "unknown"),
                })
            elif summary != "Unviable":
                bad_outcomes += 1
        return _result("cargo-mutants", killed, survived, timeout, allow_empty=(bad_outcomes == 0))
    except Exception as e:  # noqa: BLE001
        return {"error": "malformed cargo-mutants report: %s" % e, "tool": "cargo-mutants"}


PARSERS = {
    "stryker": parse_stryker,
    "pit": parse_pit,
    "muter": parse_muter,
    "mutmut": parse_mutmut,
    "go-mutesting": parse_go_mutesting,
    "cargo-mutants": parse_cargo_mutants,
}


def parse(name, text, changed_files=None):
    fn = PARSERS.get(name)
    if fn is None:
        return {"error": "unknown parser: %s" % name, "tool": name}
    if changed_files is not None and name in ("pit", "mutmut"):
        return fn(text, changed_files=changed_files)
    return fn(text)
