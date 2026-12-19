"""EXPERIMENT ONLY. Rehearse bilingual list boundaries without publishing a law.

Requires the Samgai 0.2.7 source tree, the local PDF pair and its pending import.
The regular application never discovers these research files automatically.
"""

import argparse
import json
import os
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def require(value, reason):
    if not value:
        raise ValueError(reason)


def sha(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def no_network(event, args):
    if event.startswith("socket."):
        raise RuntimeError(event)


def run(args):
    source = args.code_dir.resolve()
    sys.dont_write_bytecode = True
    sys.addaudithook(no_network)
    sys.path[:0] = [
        str(source / "scripts"),
        str(ROOT / "scripts"),
        str(source),
        str(ROOT),
    ]
    import legal_replay as system

    # Optional staged code directory can share the source tree's fixture directory.
    system.ROOT = ROOT
    sys.path[:0] = [
        str(HERE),
        str(source),
        str(ROOT),
        str(source / "scripts"),
        str(ROOT / "scripts"),
    ]
    os.environ["SAMGAI_HOME"] = str(HERE / "never-opened")
    import app
    import engine
    import legal_subpoints_check as api
    import materials
    import pypdf
    import ru
    import session

    import verify_scope
    from scope import engine as trial_engine
    from scope import reading
    from scope import session as trial_session

    require(
        all(
            Path(m.__file__).resolve().parent == source for m in (app, engine, session)
        ),
        "Unexpected system module",
    )
    require(
        all(
            Path(m.__file__).resolve().parent == HERE / "scope"
            for m in (trial_engine, trial_session, reading)
        ),
        "Unexpected trial module",
    )
    require(
        app.Index is engine.Index and app.Dialogue is session.Dialogue,
        "Application module substitution",
    )
    source_hashes = {
        Path(m.__file__).name: sha(m.__file__)
        for m in (app, engine, session, materials, api, ru, system)
    }
    prototype = {
        Path(m.__file__).name: sha(m.__file__)
        for m in (trial_engine, trial_session, reading, verify_scope)
    }
    print(
        "Experimental trial, pending staff review. No production profile or publication.",
        flush=True,
    )
    draft, reports = system.import_both(args, app, materials, api)
    output = {
        "variant": "experimental list segmentation on 0.2.7",
        "pending_staff_review": True,
        "authoritative_approval": False,
        "temporary_index": True,
        "employee_events": ["import", "import", "check"],
        "gui": False,
        "voice": False,
        "models": False,
        "deployed": False,
        "network": False,
        "script_sha256": sha(__file__),
        "control_sha256": source_hashes,
        "trial_sha256": prototype,
        "pypdf": pypdf.__version__,
        "python": sys.version.split()[0],
        "pending_sha256": sha(args.directory / "law.pending.json"),
        "manifest_sha256": sha(ROOT / "data/review/manifest.json"),
        "plan": verify_scope.prepare(draft),
        "languages": reports,
    }
    excluded = set().union(*(api.exclusions(m) for m in draft["materials"]))
    require(len(excluded) == 81, "Changed exclusion count")
    with tempfile.TemporaryDirectory(dir=HERE) as scratch:
        store = materials.Store(Path(scratch) / "disposable.sqlite")
        control = engine.Index(store, new=draft)
        trial = trial_engine.Index(store)
        require(
            control.v == trial.v and control.d == trial.d, "Different indexed materials"
        )
        for m in draft["materials"]:
            lang = m["lang"]
            result = reports[lang]
            pdf = args.directory / result["pdf_name"]
            if not pdf.is_file():
                pdf = args.directory / "archive" / m["sha256"] / result["pdf_name"]
            require(sha(pdf) == m["sha256"], "PDF changed")
            result["list_anchors"] = verify_scope.pdf_anchors(pdf, m)
            trial.readings = reading.Trial(
                trial.d, verify_scope.raw_plan(), verify_scope.PIN
            )
            before = system.all_passages(control, m, api)
            after = system.all_passages(trial, m, api)
            require(
                before == after
                and not after["bad_points"]
                and not after["bad_articles"]
                and not after["missing_69_to_84_unexpected"]
                and after["quote_133_2"]["isolated_refused"]
                and not after["quote_133_2"]["row_false_point"],
                "Control passage regression",
            )
            result.update(after)
            result.update(
                verify_scope.check(trial, m, excluded, api, trial_session, control)
            )
            require(not result["bad_exclusions"], "Excluded provision read")
            print(
                lang,
                result["counts"],
                "checked",
                result["new_occurrence_checks"],
                "occurrences",
                flush=True,
            )
        require(control.d == trial.d == store.load()[1], "Trial mutated the data")
    output["errors"] = []
    data = (json.dumps(output, indent=2, ensure_ascii=False) + "\n").encode()
    print("Report SHA-256", sha256(data).hexdigest())
    if args.save:
        file = HERE / "trial-result.json"
        with file.open("xb") as stream:
            stream.write(data)
    elif (HERE / "trial-result.json").exists():
        prior = json.loads((HERE / "trial-result.json").read_bytes())
        require(
            output["languages"] == prior["languages"],
            "Results differ from recorded trial",
        )
        if data != (HERE / "trial-result.json").read_bytes():
            print(
                "Identical checks. Metadata or code hashes differ from the recorded trial."
            )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT / "incoming/review")
    parser.add_argument(
        "--code-dir", type=Path, default=ROOT, help="Optional staged system modules"
    )
    parser.add_argument(
        "--save",
        action="store_true",
        help="Write the first trial report without replacing an existing report",
    )
    raise SystemExit(run(parser.parse_args()))
