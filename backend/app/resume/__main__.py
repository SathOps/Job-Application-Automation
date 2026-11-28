"""Resume builder and ATS checker.

    ./resume.sh                       build all resumes, then check them
    ./resume.sh build [family ...]    build only (all, or the named role families)
    ./resume.sh check [family ...]    check the PDFs already in resumes/
    ./resume.sh check ai_ml_engineer --jd posting.txt
                                      score one resume against one job description (a file, or - to paste)
    ./resume.sh refresh               download fresh job descriptions for the keyword statistics
    ./resume.sh watch                 rebuild and re-check every time profile.yaml is saved
    ./resume.sh html <family>         write the HTML version next to the PDF, to preview layout changes

Role family names: agentic_ai_engineer, ai_engineer, ai_ml_engineer, software_engineer, ml_engineer, data_scientist,
full_stack_developer, graphic_designer, ui_ux_designer, product_executive.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from app.config import get_settings
from app.profile import load_profile_with_raw
from app.resume import check as ats
from app.resume import corpus as jd_corpus
from app.resume.build import Renderer, ResumeConfigError, build_all, families_in_order, write_html

REPORT_NAME = "ATS-report.md"


def _load():  # noqa: ANN202
    settings = get_settings()
    profile, raw = load_profile_with_raw(settings.profile_path)
    return settings, profile, raw


def _pdf_for(raw: dict, settings, family: str) -> Path:  # noqa: ANN001
    fam = next(f for f in raw["targeting"]["role_families"] if f["key"] == family)
    return settings.resumes_dir / fam["resume"]


def do_build(only: list[str] | None, renderer: Renderer | None = None) -> bool:
    settings, _, raw = _load()
    t0 = time.time()
    built = build_all(raw, settings.resumes_dir, only or None, renderer=renderer)
    ok = True
    for b in built:
        note = f"{b.size_pt:g}pt" + ("" if b.gap == 1 else f", tight spacing {b.gap:g}")
        if not b.fits:
            ok = False
            note = f"{b.pages} pages! Remove a few lines from resume.families.{b.family} in profile.yaml"
        print(f"  {'✓' if b.fits else '✗'} {b.path.name}  ({note})")
    print(f"Built {len(built)} resume{'s' if len(built) != 1 else ''} in {time.time() - t0:.1f}s → "
          f"{settings.resumes_dir}")
    return ok


def do_check(only: list[str] | None, jd_file: str | None = None, *, quiet: bool = False) -> None:
    settings, _, raw = _load()
    fams = only or families_in_order(raw)
    jd_text = None
    if jd_file:
        if len(fams) != 1:
            sys.exit("With --jd, name exactly one role family, e.g. ./resume.sh check ai_ml_engineer --jd job.txt")
        jd_text = sys.stdin.read() if jd_file == "-" else Path(jd_file).read_text(encoding="utf-8")
    corpus = None if jd_text else jd_corpus.load(settings)
    reports = []
    for fam in fams:
        pdf = _pdf_for(raw, settings, fam)
        if not pdf.exists():
            print(f"  (no PDF yet for {fam}: run ./resume.sh build)")
            continue
        reports.append(ats.check_file(pdf, raw, fam, corpus, jd_text))
    if not reports:
        return
    print()
    print(ats.summary_table(reports))
    age = jd_corpus.corpus_age_days(settings)
    if corpus is not None and (age is None or age > 14):
        print("\nTip: run `./resume.sh refresh` to learn keywords from real, current job descriptions.")
    if jd_text:
        print()
        print(ats.details(reports[0]))
        return
    if not quiet:
        for r in reports:
            print()
            print(ats.details(r, verbose=False))
    if not only:
        report = settings.resumes_dir / REPORT_NAME
        report.write_text("# ATS report\n\n```\n" + ats.summary_table(reports) + "\n```\n\n"
                          + (ats.__doc__ or "").strip() + "\n\n"
                          + "\n".join(ats.details(r) for r in reports), encoding="utf-8")
        print(f"Full report: {report}")


def do_watch() -> None:
    settings, _, _ = _load()
    path = settings.profile_path
    print(f"Watching {path.name}: save it to rebuild (Ctrl+C to stop)")
    last = 0.0
    with Renderer() as renderer:
        while True:
            mtime = path.stat().st_mtime
            if mtime != last:
                last = mtime
                print(f"\n— {time.strftime('%H:%M:%S')} rebuilding")
                try:
                    do_build(None, renderer)
                    do_check(None, quiet=True)
                except (ResumeConfigError, ValueError, KeyError) as exc:
                    print(f"  ✗ {exc}")
                except Exception as exc:  # noqa: BLE001  (e.g. YAML syntax error mid-edit)
                    print(f"  ✗ {exc.__class__.__name__}: {exc}")
            time.sleep(1)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="resume.sh", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="all",
                    choices=["all", "build", "check", "refresh", "watch", "html"])
    ap.add_argument("families", nargs="*")
    ap.add_argument("--jd", help="job description file to score against (- to read from stdin)")
    args = ap.parse_args(argv)
    try:
        if args.command == "all":
            if do_build(args.families):
                do_check(args.families or None)
        elif args.command == "build":
            do_build(args.families)
        elif args.command == "check":
            do_check(args.families or None, args.jd)
        elif args.command == "refresh":
            settings, profile, _ = _load()
            counts = jd_corpus.refresh(settings, profile)
            print("Saved job descriptions per role family:",
                  ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda x: -x[1])) or "none")
        elif args.command == "watch":
            do_watch()
        elif args.command == "html":
            settings, _, raw = _load()
            for fam in args.families or families_in_order(raw):
                out = write_html(raw, fam, _pdf_for(raw, settings, fam).with_suffix(".html"))
                print(out)
    except ResumeConfigError as exc:
        sys.exit(f"profile.yaml: {exc}")
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
