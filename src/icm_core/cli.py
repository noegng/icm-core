"""Command line: icm-core [--library DIR] [--state DIR] [--backend B] COMMAND ..."""

import argparse
import json
import re
import shutil
import sqlite3
import statistics
import sys
import time
import tempfile
from contextlib import closing
from pathlib import Path

from . import __version__, backends, doctor, enrich, graph, hooks, integrate, lifecycle, mcp_server, receipt
from .app import MissingLibrary, Session, SetupError
from .frontmatter import FrontMatterError
from .library import scan
from .profile import ProfileError
from .text import words

EXAMPLE = Path(__file__).resolve().parent / "example_library"

SKELETON_CONTEXT = """# My library

Keep answers short. Check sources and say what was not verified.
"""
SKELETON_CARD = """# Review a pull request

## Checklist

Read the linked issue first. Run the tests locally. Comment on behaviour, not style.
"""


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    for parser, default in ((None, None), (common, argparse.SUPPRESS)):
        target = parser or argparse.ArgumentParser(
            prog="icm-core", formatter_class=argparse.RawDescriptionHelpFormatter,
            description="Try the local example in your browser with icm-core ui.\n\n"
                        "Find the Markdown rules for a request. The local index updates automatically.\n"
                        "  icm-core init my-library\n"
                        '  icm-core --library my-library --state my-library/.icm route "review this pull request"\n'
                        "  Edit the Markdown files and ask again.",
        )
        target.add_argument("--library", default=default,
                            help="library folder (default: $ICM_LIBRARY, config, or current folder)")
        target.add_argument("--state", default=default, help="index folder (default: LIBRARY/.icm)")
        target.add_argument("--backend", choices=["auto", "e5", "lexical"], default=default,
                            help="encoder (default: auto)")
        if parser is None:
            p = target
    p.add_argument("--version", action="version", version=f"icm-core {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND", title="Commands")
    original = sub.add_parser

    def add_parser(name, **kw):
        # Global options are accepted before or after the command.
        return original(name, parents=[common], **kw)

    sub.add_parser = add_parser
    s = sub.add_parser("init", help="start a folder with two Markdown files")
    s.add_argument("dir")
    s.add_argument("--example", action="store_true", help="copy the fictional example library")
    # Unlike other commands, the playground never resolves implicit library or state settings.
    s = original("ui", help="open a local routing playground (example library unless --library DIR)",
                 description="Try the example in a browser on 127.0.0.1 or pass --library DIR. "
                             "Uses a temporary lexical index. No --state, private rules or fallback.")
    s.add_argument("--library", default=argparse.SUPPRESS, help="trusted folder (default: bundled example)")
    s.add_argument("--port", type=int, default=0, help="loopback port (default: choose an available port)")
    s.add_argument("--no-open", action="store_true", help="print the local URL without opening a browser")
    s = sub.add_parser("preview", help="try a trusted --library DIR with a temporary lexical index")
    s.add_argument("query", nargs="+")
    s.add_argument("--budget", type=int)
    s = sub.add_parser("route", help="prepare the bounded context for a request")
    s.add_argument("query", nargs="+")
    s.add_argument("--budget", type=int)
    s.add_argument("--json", action="store_true")
    s.add_argument("--private", action="store_true", help="include private prefixes")
    lifecycle_args(s)
    s.add_argument("--explain", action="store_true", help="say why each candidate was kept or dropped")
    s.add_argument("--receipt", metavar="FILE", help="write a replayable receipt (without the request)")
    s.add_argument("--with-request", action="store_true", help="also store the request text in the receipt")
    s = sub.add_parser("index", help="refresh the index and the INDEX.md catalogues")
    s.add_argument("--no-catalogs", action="store_true")
    sub.add_parser("check", help="validate the library and report stale catalogues")
    s = sub.add_parser("search", help="rank sections (no routing filters)")
    s.add_argument("query", nargs="+")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--private", action="store_true", help="include private prefixes")
    lifecycle_args(s)
    s = sub.add_parser("replay", help="route again from a receipt and compare the decision")
    s.add_argument("receipt")
    s.add_argument("query", nargs="*", help="the request, unless the receipt holds it")
    s.add_argument("--private", action="store_true", help="allow a receipt that included private prefixes")
    s = sub.add_parser("impact", help="list what depends on a card or CONTEXT.md, and what does not")
    s.add_argument("path")
    s.add_argument("--json", action="store_true")
    s.add_argument("--private", action="store_true", help="also name private cards")
    sub.add_parser("shell", help="route several requests interactively")
    s = sub.add_parser("eval", help="score routing on a JSON file {request: [expected paths]}")
    s.add_argument("cases")
    s.add_argument("--budget", type=int)
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("doctor", help="diagnose the setup (read-only)")
    s.add_argument("--json", action="store_true")
    s.add_argument("--home", help="also inspect client configuration under this HOME")
    s.add_argument("--routing", action="store_true",
                   help="also lint routing: unreachable cards, collisions, auto_weak candidates, icm.compiled.json")
    s.add_argument("--coverage", action="store_true",
                   help="also check lifecycles, dates, references and rules that can no longer be served")
    s.add_argument("--as-of", type=date_arg, metavar="DATE", help="date used by --coverage (default: today)")
    s.add_argument("--private", action="store_true", help="name private cards in --coverage findings")
    s = sub.add_parser("enrich", help="compile tags, weak words, intents and eval cases into icm.compiled.json")
    s.add_argument("--provider", choices=["heuristic", "command"], default="heuristic",
                   help="heuristic: local and deterministic (default); command: an external program you name")
    s.add_argument("--command", dest="provider_command", nargs="+", metavar="ARG",
                   help="program and arguments of the command provider (JSON on stdin and stdout)")
    s.add_argument("--timeout", type=timeout_arg, default=60.0, help="seconds per section for the command provider")
    s.add_argument("--rebuild", action="store_true", help="recompute every entry, not only stale ones")
    s.add_argument("--dry-run", action="store_true", help="report without writing")
    s.add_argument("--private", action="store_true", help="also enrich private sections")
    s = sub.add_parser("distill", help="record a validated routing decision as an intent of a section")
    s.add_argument("id")
    s.add_argument("request", nargs="+")
    s = sub.add_parser("hook", help="run a client hook (JSON on stdin)")
    s.add_argument("client", choices=sorted(hooks.ADAPTERS))
    sub.add_parser("mcp", help="serve the read-only MCP tools over stdio")
    s = sub.add_parser("integrate", help="print or write client configuration")
    s.add_argument("client", choices=integrate.CLIENTS)
    s.add_argument("--home", help="HOME to write into (required with --write)")
    mode = s.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--yaml", choices=("mcp", "hook"),
                      help="Hermes only: print just the selected YAML fragment")
    s = sub.add_parser("setup-model", help="download the pinned E5 model and o200k vocabulary (network)")
    s.add_argument("--no-tokens", action="store_true")
    return p


def lifecycle_args(parser):
    parser.add_argument("--history", action="store_true",
                        help="also return superseded, rejected, archived and expired sections, marked as such")
    parser.add_argument("--as-of", type=date_arg, metavar="DATE", help="rules in force on DATE (default: today)")
    parser.add_argument("--scope", action="append", default=[], metavar="NAME",
                        help="leave out cards declared for other scopes (repeatable)")


def date_arg(value):
    if lifecycle.iso_date(value) is None:
        raise argparse.ArgumentTypeError("expected a YYYY-MM-DD date")
    return value


def timeout_arg(value):
    seconds = float(value)
    if not 0 < seconds <= 3600:  # also refuses nan
        raise argparse.ArgumentTypeError("timeout must be between 0 and 3600 seconds")
    return seconds


def show_route(result, as_json, out):
    if as_json:
        out.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return
    if not result["selection"] and result["contexte"] and not result["hors_budget"]:
        out.write(result["contexte"] + "\n")
        return
    sections = sum(len(item["sections"]) for item in result["selection"])
    out.write(f"{result['tokens']}/{result['budget']} tokens · {sections} sections · {result['backend']}\n")
    if result["incertain"]:
        out.write(f"To check: {result['incertain']}\n")
    if result["hors_budget"]:
        out.write(f"Over budget: {result['hors_budget']}\n")
    for item in result["selection"]:
        if item.get("via") == "intent":
            out.write(f"Via intent: {item['id']} ← {item['intent']!r}\n")
        elif item.get("via") == "fallback":
            out.write(f"Via fallback: {item['id']}\n")
    out.write((result["contexte"] or "No context selected.") + "\n")
    if result.get("suggestions_text"):
        out.write(result["suggestions_text"] + "\n")


def show_reasons(result, out):
    """The withheld cards, then the explanation, in plain lines."""
    for w in result.get("withheld", []):
        out.write(f"Withheld: {w['id']} ({w['reason']})"
                  + (f", replaced by {w['superseded_by']}" if "superseded_by" in w else "") + "\n")
    if "explain" not in result:
        return
    info = result["explain"]
    view = info["view"]
    out.write(f"View: {view['selection']} as of {view['as_of']}, history {'on' if view['history'] else 'off'}, "
              f"scopes {view['scopes'] or 'any'}; {info['sections_considered']} sections considered, "
              f"withheld {info['sections_withheld'] or 'none'}\n")
    for clause in info["clauses"]:
        out.write(f"Clause {clause['clause']!r} → {clause['how']}"
                  + (f", negated {clause['negated']}" if clause["negated"] else "") + "\n")
        for c in clause["candidates"]:
            score = f"{c['score']:.4f} clues {c['clues']} " if "score" in c else ""
            out.write(f"  {c['id']}  {score}{c['verdict']}\n")


def run_replay(session, args, out):
    """Exit 0 when the decision is the same, 1 when it changed."""
    old = receipt.read(args.receipt)
    query = " ".join(args.query) or old.get("request")
    if not query:
        raise SetupError("This receipt does not hold the request: pass it after the file name.")
    options = old["options"]
    if options["include_private"] and not args.private:
        raise SetupError("This receipt was made with private prefixes. Pass --private to replay it.")
    new = session.receipt(query, options)
    report = receipt.compare(old, new)
    out.write(json.dumps({**report, "before": old["decision"], "after": new["decision"]},
                         ensure_ascii=False, indent=2) + "\n")
    return 0 if report["same_decision"] else 1


def init(target, example):
    target = Path(target)
    if target.exists() and any(target.iterdir()):
        raise SetupError(f"{target} is not empty")
    if example:
        shutil.copytree(EXAMPLE, target, dirs_exist_ok=True)
    else:
        target.mkdir(parents=True, exist_ok=True)
        (target / "CONTEXT.md").write_text(SKELETON_CONTEXT, encoding="utf-8")
        (target / "review.md").write_text(SKELETON_CARD, encoding="utf-8")
    (target / ".gitignore").write_text(".icm/\n", encoding="utf-8")
    return target


def evaluate(session, cases, budget, out, as_json):
    hits = total = extra = exact = 0
    times, rows = [], []
    db, router, backend = session.open_router(with_fallback=True)
    with closing(db):
        for query, expected in cases.items():
            start = time.perf_counter()
            result = router.route(query, budget or session.profile.budget, session.count,
                                  exclude=session.profile.private)
            times.append((time.perf_counter() - start) * 1000)
            got = {r["id"].split("#")[0] for r in result["selection"]}
            target = set(expected)
            hits += len(target & got)
            total += len(target)
            extra += len(got - target)
            exact += int(target == got)
            rows.append({"query": query, "got": sorted(got), "missing": sorted(target - got),
                         "extra": sorted(got - target)})
        session.require_current(db)
    summary = {"cases": len(cases), "exact": exact, "expected": total, "found": hits, "extra": extra,
               "median_ms": round(statistics.median(times), 2) if times else 0, "backend": backend}
    if as_json:
        out.write(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2) + "\n")
    else:
        for r in rows:
            out.write(f"{r['query']} → {r['got']} missing {r['missing']}\n")
        out.write(f"{hits}/{total} expected files, {extra} extra, {exact}/{len(cases)} exact. "
                  f"Median {summary['median_ms']:.2f} ms ({backend}).\n")
    return summary


def sqlite_message(exc):
    """A readable cause for SQLite failures, with the fix."""
    if "fts5" in str(exc).lower():
        return (f"this Python's SQLite lacks the FTS5 extension ({exc}). "
                "Use a python.org, Homebrew or uv build of Python 3.11+.")
    return f"index unreadable ({exc}). Rebuild it with `icm-core index`."


def utf8_pipes(streams=None):
    """Hooks and MCP talk UTF-8 through pipes, whatever the system code page (Windows cp1252)."""
    for stream in streams or (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def preview(args, out):
    if not args.library or args.state is not None or args.backend is not None:
        raise SetupError("Use --library DIR preview QUERY without --state or --backend.")
    root = Path(args.library).expanduser()
    if not root.is_dir():
        raise SetupError("--library must point to an existing trusted folder.")
    context = root / "CONTEXT.md"
    if context.is_symlink() or not context.is_file():
        raise SetupError("Expected a regular CONTEXT.md in --library DIR. "
                         "On a copy, add a nonempty CONTEXT.md to each included folder. "
                         "README.md is skipped. Use a card such as guide.md with ## headings.")
    if args.budget is not None and args.budget < 1:
        raise SetupError("Choose a positive budget.")
    with tempfile.TemporaryDirectory() as state:
        session = Session(root, state, "lexical")
        if session.profile.fallback["kind"] != "none":
            raise SetupError("Preview requires a library without a fallback.")
        result = session.route(" ".join(args.query), args.budget)
        if not result.get("blocked") and not result["selection"]:
            if not session.profile.private:
                readme = root / "README.md"
                if not readme.is_symlink() and readme.is_file():
                    out.write("README.md is skipped. Copy relevant instructions into guide.md.\n")
                db, router, _ = session.open_router()
                with closing(db):
                    count = sum(nested_headings(doc["body"]) for key, doc in router.docs.items()
                                if key not in router.manual)
                    session.require_current(db)
                if count:
                    out.write(f"{count} nested heading(s) remain body text. "
                              "Use ## for a separate section.\n")
        show_route(result, False, out)
    return 0


def nested_headings(body):
    count = 0
    fence = ""
    for line in body.splitlines():
        if fence:
            if re.fullmatch(r" {0,3}" + fence + fence[0] + r"*[ \t]*", line):
                fence = ""
        elif opening := re.match(r" {0,3}(```+|~~~+)", line):
            fence = opening[1]
        elif re.match(r" {0,3}#{3,6}[ \t]+\S", line):
            count += 1
    return count


def main(argv=None, out=None):
    if out is None:
        utf8_pipes()
    out = out or sys.stdout
    argv = list(sys.argv[1:] if argv is None else argv)
    # `icm-core /mode request` is a shortcut for `icm-core route /mode request`.
    first = next((i for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or not argv[i - 1] in
                  ("--library", "--state", "--backend"))), None)
    if first is not None and argv[first].startswith("/"):
        argv.insert(first, "route")
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            target = init(args.dir, args.example)
            out.write(f"Library created in {target}. Edit the Markdown, then use route.\n")
            return 0
        if args.command == "preview":
            try:
                return preview(args, out)
            except SetupError:
                raise
            except (OSError, sqlite3.Error, ValueError, TypeError, RuntimeError):
                raise SetupError("Preview unavailable. Check access, icm.toml and a nonempty "
                                 "CONTEXT.md in every included folder.") from None
        if args.command == "ui":
            from . import ui
            if args.state is not None or args.backend is not None:
                raise SetupError("The playground uses a temporary index and the lexical backend. "
                                 "Omit --state and --backend.")
            return ui.run(args.library, args.port, args.no_open, out)
        if args.command == "hook":
            return hooks.main(args.client, args.library, args.state)
        if args.command == "doctor":
            return doctor.main(args.library, args.state, args.home, args.json, out, args.routing,
                               args.coverage, args.as_of, args.private)
        if args.command == "setup-model":
            done = backends.setup_model(tokens=not args.no_tokens)
            out.write(("Downloaded: " + ", ".join(done) if done else "Already present.") + "\n")
            return 0
        try:
            session = Session(args.library, args.state, args.backend)
        except MissingLibrary as exc:
            if args.command == "route" and not args.json:
                raise SetupError(f"{exc} For an existing folder, try "
                                 "icm-core --library DIR preview QUERY.") from None
            raise
        except SetupError:
            raise
        except ProfileError as exc:
            raise SetupError(exc.public_message) from None
        except (OSError, ValueError, TypeError):
            raise SetupError("Check --library, CONTEXT.md and your local configuration.") from None
        if args.command == "index":
            out.write(json.dumps(session.index(write_catalogs=not args.no_catalogs)) + "\n")
            return 0
        if args.command == "check":
            records, catalogs = scan(session.library, words, session.profile.messages["rules_label"],
                                     session.compiled())
            stale = [p.relative_to(session.library).as_posix() for p, s in catalogs.items()
                     if not p.exists() or p.read_text(encoding="utf-8") != s]
            out.write(f"{len(records)} sections, {len(catalogs)} catalogues. Stale: {stale}\n")
            odd = {r["path"] for r in records.values() if r.get("lifecycle", {}).get("problems")}
            if odd:
                out.write(f"{len(odd)} card(s) with lifecycle fields Core ignores: see icm-core doctor --coverage\n")
            st = enrich.status(session.library, session.profile.compiled, session.profile.messages["rules_label"],
                               session.profile.private)
            if st["present"]:
                out.write(f"{session.profile.compiled}: {st['entries']} entries, {len(st['stale'])} stale "
                          f"(ignored until icm-core enrich), {len(st['orphans'])} orphan(s)\n")
            return int(bool(stale))
        if args.command == "enrich":
            if args.provider == "command":
                if not args.provider_command:
                    raise SetupError("--provider command needs --command PROGRAM [ARGS...]")
                provider = enrich.Command(args.provider_command, args.timeout)
            else:
                provider = enrich.Heuristic()
            report = enrich.enrich(session.library, provider, session.profile.compiled,
                                   rules_label=session.profile.messages["rules_label"],
                                   private=session.profile.private, include_private=args.private,
                                   rebuild=args.rebuild, write=not args.dry_run)
            out.write(json.dumps({k: (len(v) if isinstance(v, list) and k != "failed" else v)
                                  for k, v in report.items()}, ensure_ascii=False) + "\n")
            if not args.dry_run:
                out.write("New metadata applies on the next request.\n")
            return 1 if report["failed"] else 0
        if args.command == "distill":
            entry = enrich.distill(session.library, session.profile.compiled, args.id, " ".join(args.request),
                                   rules_label=session.profile.messages["rules_label"],
                                   private=session.profile.private)
            out.write(f"{args.id}: {len(entry['distilled'])} distilled intent(s). Ready for the next request.\n")
            return 0
        if args.command == "mcp":
            return mcp_server.serve(session)
        if args.command == "integrate":
            edits, summary = integrate.plan(args.client, session.library, args.home or "~", args.state,
                                            yaml=args.yaml)
            out.write("\n".join(summary) + "\n")
            if args.write:
                if not args.home:
                    raise SetupError("--write needs an explicit --home: ICM Core never edits a profile by default.")
                for path in integrate.apply(edits, args.home):
                    out.write(f"written: {path}\n")
            return 0
        if args.command == "search":
            if args.limit < 1:
                raise SetupError("Limit must be positive")
            db, router, _ = session.open_router(view=session.view(history=args.history, as_of=args.as_of,
                                                                  scopes=args.scope))
            with closing(db):
                exclude = () if args.private else session.profile.private
                ranked = router.rank(" ".join(args.query), exclude=exclude)[: args.limit]
                session.require_current(db)
                out.write(json.dumps(ranked, ensure_ascii=False, indent=2) + "\n")
            return 0
        if args.command == "route":
            budget = args.budget
            if budget is not None and budget < 1:
                raise SetupError("Budget must be positive")
            if args.with_request and not args.receipt:
                raise SetupError("--with-request only applies to --receipt FILE")
            query = " ".join(args.query)
            if args.receipt:
                options = session.options(budget, args.private, args.history, args.as_of, args.scope)
                result, record = session.route_with_receipt(query, options, args.with_request, args.explain)
                receipt.write(args.receipt, record)
            else:
                result = session.route(query, budget, args.private, history=args.history, as_of=args.as_of,
                                       scopes=args.scope, explain=args.explain)
            if session.temporary:
                sys.stderr.write("Temporary index only. Before attaching clients, run icm-core index "
                                 "--no-catalogs with a writable --state.\n")
            show_route(result, args.json, out)
            if not args.json:
                show_reasons(result, out)
            return 0
        if args.command == "replay":
            return run_replay(session, args, out)
        if args.command == "impact":
            report = graph.impact(session, args.path, args.private)
            out.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n" if args.json
                      else graph.show(report))
            return 0
        if args.command == "eval":
            cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
            if not isinstance(cases, dict):
                raise SetupError("Cases must be a JSON object {request: [expected paths]}")
            evaluate(session, cases, args.budget, out, args.json)
            return 0
        if args.command == "shell":
            while True:
                try:
                    q = input("icm › ").strip()
                except (EOFError, KeyboardInterrupt):
                    return 0
                if q in ("", "/quit"):
                    return 0
                show_route(session.route(q), False, out)
    except (SetupError, ProfileError, FrontMatterError, OSError, ValueError, TypeError) as exc:
        sys.stderr.write(f"icm-core: {exc}\n")
        return 2
    except sqlite3.Error as exc:
        sys.stderr.write(f"icm-core: {sqlite_message(exc)}\n")
        return 2
    return 0
