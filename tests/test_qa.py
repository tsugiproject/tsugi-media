"""Catalog parsing, playback planning, and tv qa exit codes.

Browser tests are skipped unless the QA virtual environment and Google Chrome
are installed. They serve a local file and do not call the network.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from datetime import datetime, timezone

from tvutil.qa_diag import (
    NetworkLog,
    aggregate_diagnostics,
    browser_snapshot,
    cloudflare_challenge,
    cloudflare_colo,
    diagnostic_header_fields,
    failure_document,
    failure_lines,
    page_html,
    peak_in_window,
    publish_diagnostics,
)
from tvutil.qa import (
    QA_HEADER,
    QA_HEADER_VALUE,
    CaptionTrack,
    CatalogError,
    FetchResponse,
    QaConfig,
    VideoResult,
    aggregate_cache,
    apply_qa_header,
    cache_annotation,
    cache_kind,
    cache_summary_rows,
    caption_summary,
    catalog_headers,
    classify,
    exit_code,
    format_bytes,
    format_cache_line,
    format_clock,
    interpreter_action,
    is_abort,
    is_expected_csp,
    is_ignorable_url,
    judge_captions,
    load_catalog,
    media_kind,
    normalize_cache_status,
    note_cache,
    parse_age,
    parse_content_length,
    origin_of,
    problem_message,
    redact_text,
    redact_url,
    run,
    _print_result,
    sample_points,
    select_work,
    summary_lines,
    video_heading,
)

ROOT = Path(__file__).resolve().parents[1]
TV = ROOT / "bin" / "tv"
VENV_PYTHON = Path.home() / ".tsugi-media" / "qa-venv" / "bin" / "python"


def feed(items, **extra):
    document = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": extra.pop("title", "DJ4E"),
        "home_page_url": "https://video.tsugi.org/watch/DJ4E",
        "items": items,
    }
    document.update(extra)
    return document


def item(key, title=None):
    url = f"https://video.tsugi.org/embed/DJ4E/{key}"
    return {
        "id": url,
        "url": url,
        "title": title or key,
        "content_text": "",
    }


def response(document, url="https://video.tsugi.org/watch/DJ4E/catalog.json", status=200):
    body = document if isinstance(document, bytes) else json.dumps(document).encode()
    return FetchResponse(status=status, body=body, url=url, content_type="application/feed+json")


def config(url="https://video.tsugi.org/watch/DJ4E/catalog.json", **kwargs):
    values = dict(
        catalog=url,
        verbose=False,
        debug=False,
        headed=False,
        mode="default",
        limit=None,
        match=None,
        require_captions=False,
        report=None,
        timeout=15,
        artifacts="qa-results",
    )
    values.update(kwargs)
    return QaConfig(**values)


class HeaderTests(unittest.TestCase):
    def test_catalog_fetch_sets_the_qa_header(self) -> None:
        seen = {}

        def transport(url, headers, timeout):
            seen["url"] = url
            seen["headers"] = dict(headers)
            seen["timeout"] = timeout
            return response(feed([item("DJ_01_01")]))

        catalog = load_catalog(
            "https://video.tsugi.org/watch/DJ4E/catalog.json",
            timeout=9,
            transport=transport,
        )
        self.assertEqual(seen["headers"][QA_HEADER], QA_HEADER_VALUE)
        self.assertEqual(seen["headers"]["User-Agent"], "tsugi-media qa")
        self.assertEqual(seen["headers"], catalog_headers())
        self.assertEqual(seen["timeout"], 9)
        self.assertEqual(catalog.title, "DJ4E")
        self.assertEqual(catalog.items[0].identifier, "DJ_01_01")
        self.assertEqual(catalog.origins, ["https://video.tsugi.org"])

    def test_header_is_added_only_for_the_video_origin(self) -> None:
        origins = {"https://video.tsugi.org"}
        same = apply_qa_header({"Accept": "application/json"}, "https://video.tsugi.org/media/a.ts", origins)
        self.assertEqual(same[QA_HEADER], "1")
        self.assertEqual(same["Accept"], "application/json")
        other = apply_qa_header({}, "https://example.com/analytics.js", origins)
        self.assertNotIn(QA_HEADER, other)
        blob = apply_qa_header({}, "blob:https://video.tsugi.org/uuid", origins)
        self.assertNotIn(QA_HEADER, blob)
        lookalike = apply_qa_header({}, "https://video.tsugi.org.evil.com/a.ts", origins)
        self.assertNotIn(QA_HEADER, lookalike)
        self.assertIsNone(origin_of("blob:https://video.tsugi.org/uuid"))
        self.assertEqual(origin_of("https://video.tsugi.org/embed/DJ4E/DJ_01_01"), "https://video.tsugi.org")
        self.assertEqual(origin_of("http://127.0.0.1:8765/clip.mp4"), "http://127.0.0.1:8765")

    def test_existing_header_spelling_is_replaced(self) -> None:
        updated = apply_qa_header(
            {"x-tsugi-media-qa": "no"},
            "https://video.tsugi.org/a",
            {"https://video.tsugi.org"},
        )
        self.assertEqual(updated[QA_HEADER], "1")
        self.assertNotIn("x-tsugi-media-qa", updated)

    def test_urls_drop_userinfo_and_secrets(self) -> None:
        self.assertEqual(
            redact_url("https://user:secret@video.tsugi.org/watch/DJ4E/catalog.json"),
            "https://video.tsugi.org/watch/DJ4E/catalog.json",
        )
        self.assertEqual(
            redact_url("https://video.tsugi.org/a?token=abc&x=1"),
            "https://video.tsugi.org/a?token=REDACTED&x=1",
        )
        self.assertEqual(
            redact_url("https://video.tsugi.org/embed/DJ4E/DJ_01_01"),
            "https://video.tsugi.org/embed/DJ4E/DJ_01_01",
        )

    def test_favicon_and_analytics_are_not_media_failures(self) -> None:
        self.assertTrue(is_ignorable_url("https://video.tsugi.org/favicon.ico"))
        self.assertTrue(is_ignorable_url("https://www.google-analytics.com/collect"))
        self.assertEqual(media_kind("https://video.tsugi.org/media/a/index.m3u8"), "playlist")
        self.assertEqual(media_kind("https://video.tsugi.org/media/a/720/segment00001.ts"), "segment")
        self.assertEqual(media_kind("https://video.tsugi.org/media/a/captions.vtt"), "caption")
        self.assertEqual(media_kind("https://video.tsugi.org/media/a/init.mp4"), "init")
        self.assertEqual(media_kind("https://video.tsugi.org/assets/player.js"), "script")
        self.assertEqual(media_kind("https://video.tsugi.org/embed/DJ4E/DJ_01_01"), "")
        self.assertTrue(is_abort("net::ERR_ABORTED"))
        self.assertFalse(is_abort("net::ERR_CONNECTION_RESET"))
        beacon = (
            "https://static.cloudflareinsights.com/beacon.min.js/"
            "vce701823e78c4301a35b7e07294d87301792088814092"
        )
        blocked = (
            "Content-Security-Policy: The page’s settings blocked a script (script-src-elem) "
            f"at {beacon} from being executed because it violates the following directive: "
            "“script-src 'self' 'sha256-G5r51IAojHFcdZGH0m3qgJBz3XhodoBQZbyFEXSVbL8='”"
        )
        self.assertTrue(is_expected_csp(beacon, "csp"))
        self.assertTrue(is_expected_csp(text=blocked))
        self.assertFalse(
            is_expected_csp(
                text=(
                    "Content-Security-Policy: blocked a script at https://video.tsugi.org/player.js "
                    "because it violates script-src"
                )
            )
        )
        self.assertFalse(is_expected_csp("https://video.tsugi.org/media/segment00000.ts", "csp"))
        self.assertFalse(is_expected_csp(text="Uncaught Error: qa-boom"))
        self.assertEqual(
            problem_message(status=404, error=None, kind="segment", label="75%"),
            "HTTP 404 on media segment at 75%",
        )


class CatalogTests(unittest.TestCase):
    def test_pages_stay_in_order_and_a_cycle_is_an_error(self) -> None:
        pages = {
            "https://video.example/a.json": feed(
                [item("DJ_01_01"), item("DJ_01_02")],
                next_url="https://video.example/b.json",
                title="DJ4E",
            ),
            "https://video.example/b.json": feed([item("DJ_02_01")], title="ignored"),
        }

        def transport(url, headers, timeout):
            self.assertEqual(headers[QA_HEADER], "1")
            return response(pages[url], url=url)

        catalog = load_catalog("https://video.example/a.json", timeout=5, transport=transport)
        self.assertEqual([entry.identifier for entry in catalog.items], ["DJ_01_01", "DJ_01_02", "DJ_02_01"])
        self.assertEqual(catalog.pages, 2)
        self.assertEqual(catalog.title, "DJ4E")

        def cycle(url, headers, timeout):
            return response(feed([item("DJ_01_01")], next_url="https://video.example/a.json"), url=url)

        with self.assertRaises(CatalogError) as raised:
            load_catalog("https://video.example/a.json", timeout=5, transport=cycle)
        self.assertIn("repeated", str(raised.exception))

    def test_relative_next_url_is_resolved(self) -> None:
        def transport(url, headers, timeout):
            if url.endswith("/a.json"):
                return response(feed([item("DJ_01_01")], next_url="b.json"), url=url)
            return response(feed([item("DJ_01_02")]), url=url)

        catalog = load_catalog("https://video.example/watch/a.json", timeout=5, transport=transport)
        self.assertEqual([entry.identifier for entry in catalog.items], ["DJ_01_01", "DJ_01_02"])

    def test_malformed_entries_are_kept_and_named(self) -> None:
        document = feed(
            [
                item("DJ_01_01"),
                "nope",
                {"title": "Missing url"},
                {"url": "not-a-url", "title": "Bad scheme", "id": "x"},
                {"url": "https://video.tsugi.org/embed/DJ4E/DJ_02_01"},
            ]
        )

        def transport(url, headers, timeout):
            return response(document)

        catalog = load_catalog("https://video.tsugi.org/watch/DJ4E/catalog.json", timeout=5, transport=transport)
        self.assertEqual(catalog.items[1].problems, ["Item 2 is not an object"])
        self.assertFalse(catalog.items[1].valid)
        self.assertIn("missing a url", catalog.items[2].problems[0])
        self.assertIn("not http", catalog.items[3].problems[0])
        self.assertTrue(catalog.items[4].valid)
        self.assertEqual(catalog.items[4].identifier, "DJ_02_01")
        self.assertIn("Missing title", catalog.items[4].warnings)
        self.assertIn("Missing id", catalog.items[4].warnings)

    def test_bad_catalog_shapes(self) -> None:
        def transport_for(document, status=200):
            def transport(url, headers, timeout):
                return response(document, status=status)

            return transport

        with self.assertRaises(CatalogError):
            load_catalog("ftp://video.example/a.json", timeout=5, transport=transport_for(feed([])))
        with self.assertRaises(CatalogError) as http_error:
            load_catalog(
                "https://video.example/a.json",
                timeout=5,
                transport=transport_for(feed([]), status=404),
            )
        self.assertIn("HTTP 404", str(http_error.exception))
        with self.assertRaises(CatalogError) as json_error:
            load_catalog(
                "https://video.example/a.json",
                timeout=5,
                transport=lambda url, headers, timeout: response(b"not-json"),
            )
        self.assertIn("not valid JSON", str(json_error.exception))
        with self.assertRaises(CatalogError):
            load_catalog(
                "https://video.example/a.json",
                timeout=5,
                transport=transport_for({"version": "nope", "title": "X", "items": []}),
            )
        with self.assertRaises(CatalogError):
            load_catalog(
                "https://video.example/a.json",
                timeout=5,
                transport=transport_for({"version": "https://jsonfeed.org/version/1.1", "title": "X"}),
            )

    def test_filter_duplicates_and_limit_keep_catalog_order(self) -> None:
        document = feed(
            [
                item("DJ_01_01", "Intro"),
                item("DJ_01_02", "Django models"),
                item("DJ_01_01", "Intro again"),
                "bad",
                item("DJ_09_01", "Later"),
            ]
        )
        catalog = load_catalog(
            "https://video.tsugi.org/watch/DJ4E/catalog.json",
            timeout=5,
            transport=lambda url, headers, timeout: response(document),
        )
        plan = select_work(catalog, match="django", limit=None)
        self.assertEqual([item.identifier for item in plan.items], ["DJ_01_02"])
        plan = select_work(catalog, match=None, limit=None)
        self.assertEqual(
            [(item.identifier, item.action) for item in plan.items],
            [
                ("DJ_01_01", "test"),
                ("DJ_01_02", "test"),
                ("DJ_01_01", "duplicate"),
                ("item-4", "invalid"),
                ("DJ_09_01", "test"),
            ],
        )
        limited = select_work(catalog, match=None, limit=1)
        self.assertEqual([(item.identifier, item.action) for item in limited.items], [("DJ_01_01", "test")])
        empty = select_work(catalog, match="zzzz", limit=None)
        self.assertIn("No videos match", empty.message or "")
        blank = load_catalog(
            "https://video.tsugi.org/watch/DJ4E/catalog.json",
            timeout=5,
            transport=lambda url, headers, timeout: response(feed([])),
        )
        none = select_work(blank, match=None, limit=None)
        self.assertIn("no videos", none.message or "")


class PlanTests(unittest.TestCase):
    def test_short_videos_drop_overlapping_seeks(self) -> None:
        self.assertEqual([(point.label, point.play_to_end) for point in sample_points(2)], [("beginning", True)])
        self.assertEqual([(point.label, point.play_to_end) for point in sample_points(4)], [("beginning", True)])
        ten = sample_points(10)
        self.assertEqual([point.label for point in ten], ["beginning", "50%"])
        self.assertTrue(ten[-1].play_to_end)
        self.assertAlmostEqual(ten[1].seconds, 5.0)
        twenty = sample_points(20)
        self.assertEqual([point.label for point in twenty], ["beginning", "25%", "50%", "75%"])
        self.assertTrue(twenty[-1].play_to_end)
        self.assertFalse(any(point.label == "5s before end" for point in twenty))
        forty = sample_points(40)
        self.assertEqual([point.label for point in forty], ["beginning", "25%", "50%", "75%", "5s before end"])
        self.assertAlmostEqual(forty[-1].seconds, 35.0)
        self.assertTrue(forty[-1].play_to_end)
        self.assertFalse(forty[0].play_to_end)
        long = sample_points(453.2)
        self.assertEqual(len(long), 5)
        self.assertAlmostEqual(long[1].seconds, 113.3, places=2)
        self.assertAlmostEqual(long[-1].seconds, 448.2, places=2)
        self.assertEqual(sample_points(0), [])
        self.assertEqual(sample_points(float("inf")), [])
        self.assertEqual(sample_points(float("nan")), [])

    def test_captions_warn_unless_required_and_a_broken_track_fails(self) -> None:
        missing_fail, missing_warn = judge_captions([], require=False)
        self.assertEqual(missing_warn, ["Missing captions"])
        self.assertEqual(missing_fail, [])
        required_fail, required_warn = judge_captions([], require=True)
        self.assertEqual(required_fail, ["Missing captions"])
        self.assertEqual(required_warn, [])
        good = CaptionTrack("captions", "en", "English", 2, 117, 0.0, 452.1)
        self.assertEqual(judge_captions([good], require=False), ([], []))
        early = CaptionTrack("captions", "en", "English", 0, 2, 0.0, 4.0)
        self.assertEqual(judge_captions([early], require=False), ([], []))
        self.assertIn("en, 117 cues", caption_summary([good]))
        broken = [
            CaptionTrack("captions", "en", "English", 3, 0, None, None),
            CaptionTrack("captions", "es", "Spanish", 2, 0, None, None),
            CaptionTrack("captions", "fr", "French", 1, 0, None, None),
            CaptionTrack("captions", "de", "German", 2, 2, 5.0, 1.0),
        ]
        failures, warnings = judge_captions(broken, require=False)
        self.assertEqual(warnings, [])
        self.assertEqual(
            failures,
            [
                "Caption track failed to load (en)",
                "Caption track has no cues (es)",
                "Caption track did not load (fr)",
                "Caption cues have invalid timestamps (de)",
            ],
        )

    def test_classification_and_summary(self) -> None:
        self.assertEqual(classify([], []), "pass")
        self.assertEqual(classify([], ["Missing captions"]), "warn")
        self.assertEqual(classify(["Playback stalled at 0.0 seconds"], ["Slow startup"]), "fail")
        self.assertEqual(format_clock(45), "45s")
        self.assertEqual(format_clock(2052), "34m12s")
        self.assertEqual(format_clock(3661), "1h01m01s")
        results = [
            VideoResult("DJ_03_02", "Three", "https://video.example/a", "warn", 1, warnings=["Missing captions"]),
            VideoResult(
                "DJ_07_03",
                "Seven",
                "https://user:pw@video.example/embed/DJ4E/DJ_07_03",
                "fail",
                2,
                failures=["HTTP 404 on media segment at 75%"],
            ),
            VideoResult("DJ_01_01", "One", "https://video.example/c", "pass", 3),
        ]
        text = "\n".join(
            summary_lines(title="DJ4E", results=results, elapsed=252, error=None, note=None)
        )
        self.assertIn("QA SUMMARY", text)
        self.assertIn("Videos tested:", text)
        self.assertIn("Passed:", text)
        self.assertIn("WARN  DJ_03_02  Missing captions", text)
        self.assertIn("FAIL  DJ_07_03  HTTP 404 on media segment at 75%", text)
        self.assertNotIn("user:pw", text)
        self.assertNotIn("Cache:", text)
        self.assertIn("https://video.example/embed/DJ4E/DJ_07_03", text)
        self.assertEqual(exit_code(results=results, error=None, interrupted=False), 1)
        self.assertEqual(exit_code(results=results[:1], error=None, interrupted=False), 0)
        self.assertEqual(exit_code(results=[], error=None, interrupted=False), 1)
        self.assertEqual(exit_code(results=[], error="Catalog request failed", interrupted=False), 2)
        self.assertEqual(exit_code(results=results, error=None, interrupted=True), 130)

    def test_interpreter_choice_does_not_need_playwright(self) -> None:
        self.assertEqual(
            interpreter_action(in_venv=False, importable=False, venv_exists=True, already_reexec=False),
            "reexec",
        )
        self.assertEqual(
            interpreter_action(in_venv=True, importable=True, venv_exists=True, already_reexec=True),
            "use",
        )
        self.assertEqual(
            interpreter_action(in_venv=True, importable=False, venv_exists=True, already_reexec=True),
            "missing",
        )
        self.assertEqual(
            interpreter_action(in_venv=False, importable=True, venv_exists=False, already_reexec=False),
            "use",
        )
        self.assertEqual(
            interpreter_action(in_venv=False, importable=False, venv_exists=False, already_reexec=False),
            "missing",
        )

    def test_debug_implies_verbose(self) -> None:
        from argparse import Namespace

        built = QaConfig.from_args(
            Namespace(
                catalog="https://video.example/a.json",
                verbose=False,
                debug=True,
                headed=False,
                quick=False,
                full=False,
                limit=None,
                match="  DJ_01  ",
                require_captions=False,
                report=None,
                timeout=15,
                artifacts="qa-results",
            )
        )
        self.assertTrue(built.debug)
        self.assertTrue(built.verbose)
        self.assertEqual(built.match, "DJ_01")
        self.assertEqual(built.mode, "default")


class CacheTests(unittest.TestCase):
    def test_cloudflare_status_is_counted_by_kind(self) -> None:
        self.assertEqual(normalize_cache_status(" hit "), "HIT")
        self.assertIsNone(normalize_cache_status("nope status"))
        self.assertEqual(parse_age("2626"), 2626)
        self.assertIsNone(parse_age("12.5"))
        self.assertEqual(parse_content_length("901084"), 901084)
        self.assertEqual(cache_kind("https://video.tsugi.org/a/index.m3u8", "xhr"), "playlist")
        self.assertEqual(cache_kind("https://video.tsugi.org/a/segment00000.ts", "fetch"), "segment")
        self.assertEqual(cache_kind("https://video.tsugi.org/embed/DJ4E/DJ_01_01", "document"), "page")
        self.assertEqual(cache_annotation("HIT", 12), " HIT age=12s")
        self.assertEqual(cache_annotation("MISS", 0), " MISS")
        self.assertEqual(cache_annotation(None, None), "")

        cache: dict = {}
        note_cache(cache, kind="playlist", status="HIT", age=2626, size=400)
        note_cache(cache, kind="playlist", status="HIT", age=2610, size=800)
        note_cache(cache, kind="segment", status="HIT", age=0, size=900000)
        note_cache(cache, kind="segment", status="MISS", age=None, size=901084)
        note_cache(cache, kind="caption", status="HIT", age=100, size=2000)
        note_cache(cache, kind="page", status="DYNAMIC", age=None, size=12000)
        note_cache(cache, kind="script", status="HIT", age=50, size=3000)
        note_cache(cache, kind="segment", status=None)

        self.assertEqual(cache["by_kind"]["segment"], {"HIT": 1, "MISS": 1})
        self.assertEqual(cache["age"]["playlist"], {"min": 2610, "max": 2626})
        self.assertEqual(cache["bytes"]["segment"]["MISS"], 901084)
        self.assertEqual(cache["observed"], 7)
        self.assertEqual(cache["unmarked"], 1)
        self.assertEqual(
            format_cache_line(cache),
            "Cache  playlist 2 hit (age 43m30s-43m46s) · "
            "segment 1 hit, 1 miss (50% hit, age 0s, 880KB missed) · "
            "caption 1 hit (age 1m40s) · "
            "script 1 hit (age 50s)",
        )
        self.assertNotIn("page", format_cache_line(cache) or "")
        self.assertEqual(format_bytes(901084), "880KB")

        cold: dict = {}
        note_cache(cold, kind="page", status=None)
        note_cache(cold, kind="segment", status=None)
        self.assertEqual(
            format_cache_line(cold),
            "Cache  CF-Cache-Status was not on 2 responses",
        )

        results = [
            VideoResult("DJ_01_01", "One", "https://video.example/a", "pass", 1, cache=cache),
            VideoResult("DJ_01_02", "Two", "https://video.example/b", "pass", 1, cache=cache),
        ]
        rows = cache_summary_rows(results)
        self.assertEqual(rows[0], "playlist 4 hit (age 43m30s-43m46s)")
        self.assertIn("2 miss (50% hit", rows[1])
        text = "\n".join(summary_lines(title="DJ4E", results=results, elapsed=10, error=None, note=None))
        self.assertIn("Cache:            playlist 4 hit", text)
        merged = aggregate_cache(results)
        self.assertEqual(merged["bytes"]["segment"]["MISS"], 901084 * 2)
        self.assertIsNone(VideoResult("x", "t", "https://video.example/c", "pass", 1).as_dict()["cache"])
        self.assertEqual(results[0].as_dict()["cache"]["by_kind"]["caption"]["HIT"], 1)

    def test_per_video_cache_line_is_verbose_only(self) -> None:
        import io
        from contextlib import redirect_stdout

        result = VideoResult(
            "DJ_01_01",
            "One",
            "https://video.example/a",
            "pass",
            1.25,
            cache={"by_kind": {"segment": {"HIT": 2}}, "observed": 2},
        )
        quiet = io.StringIO()
        with redirect_stdout(quiet):
            _print_result(result)
        self.assertNotIn("Cache", quiet.getvalue())
        self.assertIn("PASS 1.25s", quiet.getvalue())
        loud = io.StringIO()
        with redirect_stdout(loud):
            _print_result(result, verbose=True)
        self.assertIn("Cache  segment 2 hit", loud.getvalue())


class RunTests(unittest.TestCase):
    def test_exit_codes_and_incremental_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "qa.json"

            def transport(url, headers, timeout):
                return response(
                    feed(
                        [
                            item("DJ_01_01", "One"),
                            item("DJ_01_02", "Two"),
                        ]
                    )
                )

            calls = []

            class Session:
                version = "Chrome 1.2.3"

                def __init__(self) -> None:
                    self.closed = False

                def test_video(self, item, clock):
                    calls.append(item.identifier)
                    if item.identifier == "DJ_01_02":
                        raise KeyboardInterrupt
                    return VideoResult(item.identifier, item.title, item.url, "pass", 1.25, index=item.index)

                def close(self) -> None:
                    self.closed = True

            session = Session()
            code = run(
                config(report=str(report_path), artifacts=str(Path(tmp) / "artifacts"), verbose=True),
                transport=transport,
                browser_factory=lambda _config, _origins: session,
            )
            self.assertEqual(code, 130)
            self.assertTrue(session.closed)
            self.assertEqual(calls, ["DJ_01_01", "DJ_01_02"])
            saved = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertTrue(saved["interrupted"])
            self.assertIsNotNone(saved["finished_at"])
            self.assertEqual(saved["results"][0]["status"], "pass")
            self.assertEqual(saved["configuration"]["qa_header"]["name"], QA_HEADER)
            self.assertEqual(saved["summary"]["passed"], 1)
            self.assertEqual(saved["browser"]["version"], "Chrome 1.2.3")
            summary = json.loads((Path(tmp) / "artifacts" / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["summary"]["passed"], 1)
            self.assertEqual(summary["diagnostics"]["requests"], 0)
            self.assertIn("failures_by_phase", summary["diagnostics"])
            self.assertNotIn("X-Tsugi-Media-QA", json.dumps(summary))

            def fail_then_pass(item, clock):
                if item.identifier == "DJ_01_01":
                    return VideoResult(
                        item.identifier,
                        item.title,
                        item.url,
                        "fail",
                        0.4,
                        failures=["Playback stalled at 0.0 seconds"],
                    )
                return VideoResult(item.identifier, item.title, item.url, "warn", 0.4, warnings=["Slow startup"])

            class Both:
                version = "Chrome 1.2.3"

                def test_video(self, item, clock):
                    return fail_then_pass(item, clock)

                def close(self) -> None:
                    return None

            code = run(
                config(artifacts=str(Path(tmp) / "both")),
                transport=transport,
                browser_factory=lambda *_args: Both(),
            )
            self.assertEqual(code, 1)

            code = run(
                config(match="zzzz"),
                transport=transport,
                browser_factory=lambda *_args: (_ for _ in ()).throw(AssertionError("browser should stay closed")),
            )
            self.assertEqual(code, 1)

    def test_catalog_errors_do_not_open_a_browser(self) -> None:
        opened = []

        def transport(url, headers, timeout):
            return response(b"{", status=200)

        code = run(
            config("https://video.example/missing.json"),
            transport=transport,
            browser_factory=lambda *_args: opened.append(True),
        )
        self.assertEqual(code, 2)
        self.assertEqual(opened, [])

    def test_a_bad_entry_is_a_failure_without_a_browser(self) -> None:
        def transport(url, headers, timeout):
            return response(feed(["nope"]))

        with tempfile.TemporaryDirectory() as tmp:
            code = run(
                config(artifacts=str(Path(tmp) / "artifacts")),
                transport=transport,
                browser_factory=lambda *_args: (_ for _ in ()).throw(AssertionError("no browser")),
            )
        self.assertEqual(code, 1)

    def test_startup_does_not_import_playwright(self) -> None:
        probe = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; import tvutil.cli; import tvutil.qa; import tvutil.qa_browser; "
                "raise SystemExit(0 if 'playwright' not in sys.modules else 1)",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(probe.returncode, 0, probe.stderr)


class CliTests(unittest.TestCase):
    def test_help_lists_qa_and_quick_full_conflict(self) -> None:
        help_result = subprocess.run([str(TV), "help"], capture_output=True, text=True)
        self.assertEqual(help_result.returncode, 0)
        self.assertIn("qa", help_result.stdout)
        conflict = subprocess.run(
            [str(TV), "qa", "--quick", "--full", "https://video.example/catalog.json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(conflict.returncode, 2)
        self.assertIn("not allowed", conflict.stderr)
        rejected = subprocess.run([str(TV), "qa", "ftp://video.example/catalog.json"], capture_output=True, text=True)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn("http", (rejected.stdout + rejected.stderr).lower())
        limited = subprocess.run(
            [str(TV), "qa", "--limit", "0", "https://video.example/catalog.json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(limited.returncode, 2)

    def test_installer_does_not_download_browsers(self) -> None:
        script = (ROOT / "bin" / "install-qa.sh").read_text(encoding="utf-8")
        self.assertNotIn("playwright install", script)
        self.assertIn("qa-venv", script)
        requirements = (ROOT / "requirements-qa.txt").read_text(encoding="utf-8")
        self.assertIn("playwright", requirements)
        checked = subprocess.run(["bash", "-n", str(ROOT / "bin" / "install-qa.sh")], capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)


class DiagnosticTests(unittest.TestCase):
    def test_header_allowlist_drops_secrets(self) -> None:
        fields = diagnostic_header_fields(
            {
                "Content-Type": "text/html; charset=utf-8",
                "CF-Ray": "8b1d4e3a2c7f8d21-EWR",
                "CF-Cache-Status": "MISS",
                "cf-mitigated": "challenge",
                "Age": "40",
                "Server": "cloudflare",
                "Retry-After": "30",
                "Set-Cookie": "session=sekrit",
                "Cookie": "session=sekrit",
                "Authorization": "Bearer sekrit",
                "X-Tsugi-Media-QA": "1",
            }
        )
        self.assertEqual(fields["content_type"], "text/html")
        self.assertEqual(fields["cf_ray"], "8b1d4e3a2c7f8d21-EWR")
        self.assertEqual(fields["cf_cache_status"], "MISS")
        self.assertEqual(fields["cf_mitigated"], "challenge")
        self.assertEqual(fields["age"], 40)
        self.assertEqual(fields["server"], "cloudflare")
        self.assertEqual(fields["retry_after"], "30")
        self.assertNotIn("sekrit", json.dumps(fields))
        self.assertNotIn("X-Tsugi-Media-QA", json.dumps(fields))
        self.assertEqual(cloudflare_colo(fields["cf_ray"]), "EWR")
        self.assertIsNone(cloudflare_colo("no-code-here"))

    def test_outstanding_requests_are_frozen_before_teardown(self) -> None:
        start = datetime(2026, 12, 15, 21, 43, 12, tzinfo=timezone.utc)
        log = NetworkLog(wall_start=start, mono_start=100.0)
        log.start(
            "embed",
            method="GET",
            url="https://video.example/embed/DJ4E/DJ_03_04?token=sekrit",
            resource_type="document",
            now=100.0,
            phase="open",
            wall=1_000.0,
        )
        log.start(
            "segment",
            method="GET",
            url="https://video.example/media/segment00000.ts",
            resource_type="media",
            now=101.0,
            phase="open",
            wall=1_001.0,
        )
        log.headers(
            "segment",
            status=206,
            fields=diagnostic_header_fields({"CF-Ray": "abcd-ORD", "CF-Cache-Status": "MISS"}),
            now=101.4,
        )
        log.finish("segment", now=101.5)
        frozen = log.freeze(115.01)
        log.fail("embed", error="net::ERR_ABORTED", now=115.2, expected=True)
        log.start(
            "late",
            method="GET",
            url="https://video.example/after-close",
            resource_type="document",
            now=115.3,
            phase="open",
        )
        view = log.view(120.0)
        self.assertEqual(len(view["outstanding"]), 1)
        hanging = view["outstanding"][0]
        self.assertEqual(hanging["state"], "awaiting headers")
        self.assertEqual(hanging["path"], "/embed/DJ4E/DJ_03_04?token=sekrit")
        self.assertEqual(hanging["elapsed_seconds"], 15.01)
        self.assertFalse(hanging["headers_received"])
        self.assertFalse(hanging["download_complete"])
        self.assertEqual(view["request_count"], 2)
        self.assertEqual(len(view["requests"]), 2)
        finished = next(item for item in view["requests"] if item["resource_type"] == "media")
        self.assertEqual(finished["state"], "complete")
        self.assertTrue(finished["download_complete"])
        self.assertEqual(finished["cf_ray"], "abcd-ORD")
        self.assertEqual(view["colos"], {"ORD": 1})
        self.assertEqual(view["expected_cancellations"], 0)
        self.assertEqual(frozen["outstanding"][0]["url"], hanging["url"])

    def test_aborts_are_recorded_apart_from_failures(self) -> None:
        log = NetworkLog(wall_start=datetime.now(timezone.utc), mono_start=0.0)
        log.start("gone", method="GET", url="https://video.example/a.ts", resource_type="media", now=1.0, phase="25%")
        log.fail("gone", error="net::ERR_ABORTED", now=1.2, expected=False)
        log.start("reset", method="GET", url="https://video.example/b.ts", resource_type="media", now=2.0, phase="25%")
        log.fail("reset", error="net::ERR_CONNECTION_RESET", now=3.5, expected=False)
        log.start("missing", method="GET", url="https://video.example/c.ts", resource_type="media", now=4.0, phase="50%")
        log.headers("missing", status=404, fields=diagnostic_header_fields({"CF-Ray": "ffff-IAD"}), now=4.2)
        log.finish("missing", now=4.3)
        view = log.view(5.0)
        self.assertEqual(view["expected_cancellations"], 1)
        self.assertEqual(len(view["network_failures"]), 1)
        self.assertEqual(view["network_failures"][0]["error"], "net::ERR_CONNECTION_RESET")
        self.assertEqual(view["http_errors"][0]["status"], 404)
        self.assertEqual(view["http_errors"][0]["cf_ray"], "ffff-IAD")
        self.assertEqual(view["requests"][0]["state"], "failed")
        self.assertTrue(view["requests"][0]["expected_cancel"])

    def test_challenge_signals_ignore_a_normal_cloudflare_response(self) -> None:
        plain = [{"cf_mitigated": None, "server": "cloudflare", "path": "/embed/DJ4E/DJ_03_04", "url": "https://video.example/a"}]
        self.assertFalse(cloudflare_challenge(requests=plain, title="DJ 03.04", html="<video id='video'>")["detected"])
        blocked = cloudflare_challenge(
            requests=[{"cf_mitigated": "challenge", "path": "/embed/DJ4E/DJ_03_04"}],
            title="Just a moment...",
            html="<div id='cf-browser-verification'>Enable JavaScript and cookies to continue</div>",
        )
        self.assertTrue(blocked["detected"])
        self.assertTrue(any(reason.startswith("cf-mitigated:") for reason in blocked["reasons"]))
        csp = "Loading https://static.cloudflareinsights.com/beacon.min.js violates script-src"
        self.assertFalse(cloudflare_challenge(requests=plain, title="Clip", html=csp)["detected"])
        self.assertTrue(
            cloudflare_challenge(requests=[], page_url="https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/orchestrate")[
                "detected"
            ]
        )

    def test_page_html_is_bounded_and_redacted(self) -> None:
        html = "<p>Cookie: session=sekrit</p><a href='https://video.example/a?token=sekrit'>x</a>" + ("y" * 20)
        text = page_html(html, error=None, redact=redact_text)
        self.assertNotIn("sekrit", text)
        self.assertIn("Cookie: REDACTED", text)
        self.assertIn("token=REDACTED", text)
        huge = page_html("z" * 600_000, error=None, redact=lambda value: value)
        self.assertLess(len(huge), 600_000)
        self.assertIn("truncated", huge)
        missing = page_html(None, error="page already closed", redact=lambda value: value)
        self.assertIn("page already closed", missing)

    def test_failure_block_and_run_summary(self) -> None:
        diagnostics = {
            "phase": "open",
            "http_errors": [],
            "network_failures": [],
            "outstanding": [
                {
                    "method": "GET",
                    "path": "/embed/DJ4E/DJ_03_04",
                    "elapsed_seconds": 15.01,
                    "state": "awaiting headers",
                    "status": None,
                    "cf_ray": None,
                }
            ],
            "browser_errors": 0,
            "js_exceptions": 0,
            "expected_cancellations": 0,
            "cloudflare_challenge": False,
            "challenge_reasons": [],
            "request_count": 1,
            "request_starts": [10.0, 10.2, 10.4, 20.0],
            "colos": {"EWR": 4, "ORD": 1},
            "slowest": [
                {
                    "video": "DJ_03_04",
                    "elapsed_seconds": 15.01,
                    "method": "GET",
                    "path": "/embed/DJ4E/DJ_03_04",
                    "status": None,
                    "state": "awaiting headers",
                    "cf_ray": None,
                }
            ],
        }
        lines = failure_lines(
            diagnostics,
            ["qa-results/DJ_03_04.png", "qa-results/DJ_03_04.json", "qa-results/DJ_03_04.html"],
        )
        text = "\n".join(lines)
        self.assertIn("HTTP errors: 0", text)
        self.assertIn("Network failures: 0", text)
        self.assertIn("Outstanding requests: 1", text)
        self.assertIn("15.01s GET /embed/DJ4E/DJ_03_04 (awaiting headers)", text)
        self.assertIn("Browser errors: 0", text)
        self.assertIn("Cloudflare challenge: not detected", text)
        self.assertIn("qa-results/DJ_03_04.json", text)
        result = VideoResult(
            "DJ_03_04",
            "Debugging",
            "https://video.example/embed/DJ4E/DJ_03_04",
            "fail",
            15.12,
            failures=["Timed out opening embed page"],
            diagnostics=diagnostics,
            screenshot="qa-results/DJ_03_04.png",
            diagnostics_path="qa-results/DJ_03_04.json",
            page_path="qa-results/DJ_03_04.html",
        )
        import io
        from contextlib import redirect_stdout

        quiet = io.StringIO()
        with redirect_stdout(quiet):
            _print_result(result)
        printed = quiet.getvalue()
        self.assertIn("FAIL 15.12s  Timed out opening embed page", printed)
        self.assertIn("15.01s GET /embed/DJ4E/DJ_03_04 (awaiting headers)", printed)
        self.assertNotIn("X-Tsugi-Media-QA", printed)
        passed = VideoResult("DJ_01_01", "One", "https://video.example/a", "pass", 1.25)
        quiet = io.StringIO()
        with redirect_stdout(quiet):
            _print_result(passed)
        self.assertNotIn("Outstanding", quiet.getvalue())
        self.assertIn("PASS 1.25s", quiet.getvalue())

        other = VideoResult(
            "DJ_07_01",
            "Seven",
            "https://video.example/embed/DJ4E/DJ_07_01",
            "fail",
            15.1,
            diagnostics={
                "phase": "open",
                "http_errors": [
                    {
                        "status": 403,
                        "method": "GET",
                        "path": "/embed/DJ4E/DJ_07_01",
                        "elapsed_seconds": 0.4,
                        "cf_ray": "zzzz-EWR",
                    }
                ],
                "network_failures": [{"error": "net::ERR_CONNECTION_RESET", "expected_cancel": False}],
                "outstanding": [{"path": "/embed/DJ4E/DJ_07_01"}],
                "js_exceptions": 2,
                "browser_errors": 1,
                "cloudflare_challenge": True,
                "request_count": 3,
                "request_starts": [20.0, 20.5],
                "colos": {"EWR": 2},
                "slowest": [],
            },
        )
        rollup = aggregate_diagnostics([result, other, passed], elapsed=30.0)
        self.assertEqual(rollup["failures_by_phase"], {"open": 2})
        self.assertEqual(rollup["http_errors_by_status"], {"403": 1})
        self.assertEqual(rollup["network_failures_by_reason"], {"net::ERR_CONNECTION_RESET": 1})
        self.assertEqual(rollup["cloudflare_challenges"], 1)
        self.assertEqual(rollup["tests_with_outstanding_requests"], 2)
        self.assertEqual(rollup["javascript_exceptions"], 2)
        self.assertEqual(rollup["requests"], 4)
        self.assertEqual(rollup["peak_requests_1s"], 3)
        self.assertEqual(rollup["peak_requests_10s"], 5)
        self.assertEqual(rollup["cloudflare_data_centers"]["EWR"], 6)
        self.assertEqual(rollup["slowest_requests"][0]["video"], "DJ_03_04")
        self.assertNotIn("request_starts", publish_diagnostics(diagnostics))
        summary = "\n".join(summary_lines(title="DJ4E", results=[result, other], elapsed=30, error=None, note=None))
        self.assertIn("QA SUMMARY", summary)
        self.assertIn("DIAGNOSTICS", summary)
        self.assertRegex(summary, r"Failures by phase:\s+open 2")
        self.assertRegex(summary, r"HTTP errors:\s+403 1")
        self.assertIn("peak 3 in 1s, 5 in 10s", summary)
        self.assertIn("FAIL  DJ_03_04  Timed out opening embed page", summary)
        document = failure_document(
            identification={"id": "DJ_03_04", "url": "https://video.example/embed/DJ4E/DJ_03_04", "elapsed_seconds": 15.12},
            failures=["Timed out opening embed page"],
            warnings=[],
            diagnostics=diagnostics,
            requests=[{"method": "GET", "url": "https://video.example/embed/DJ4E/DJ_03_04", "state": "awaiting headers"}],
            browser=browser_snapshot(
                {
                    "title": "DJ 03.04",
                    "url": "https://video.example/embed/DJ4E/DJ_03_04",
                    "readyState": "loading",
                    "video": None,
                    "hlsErrors": [{"type": "networkError", "details": "manifestLoadTimeOut", "fatal": True, "message": "timeout"}],
                }
            ),
            console=[],
            exceptions=[],
        )
        self.assertEqual(document["phase"], "open")
        self.assertEqual(document["browser"]["ready_state"], "loading")
        self.assertEqual(document["browser"]["hls_errors"][0]["details"], "manifestLoadTimeOut")
        self.assertNotIn("cookie", json.dumps(document).lower())
        self.assertEqual(peak_in_window([0, 0.2, 0.4, 5.0, 5.5, 20.0], 1.0), 3)
        self.assertEqual(peak_in_window([0, 0.2, 0.4, 5.0, 5.5, 20.0], 10.0), 5)
        stamp = video_heading(15, 97, "DJ_03_04", datetime(2026, 12, 15, 21, 43, 12))
        self.assertEqual(stamp, "[15/97] DJ_03_04  2026-12-15 21:43:12")


def _qa_ready() -> bool:
    if not VENV_PYTHON.is_file():
        return False
    if not Path("/Applications/Google Chrome.app").is_dir() and shutil.which("google-chrome") is None:
        return False
    probe = subprocess.run([str(VENV_PYTHON), "-c", "import playwright"], capture_output=True)
    return probe.returncode == 0


@unittest.skipUnless(_qa_ready() and shutil.which("ffmpeg"), "QA venv, Chrome, or ffmpeg is not installed")
class BrowserIntegrationTests(unittest.TestCase):
    def test_local_page_plays_and_tags_only_the_video_origin(self) -> None:
        ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True)
        if ffmpeg.returncode != 0:
            self.skipTest("ffmpeg is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = folder / "clip.mp4"
            made = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=size=160x120:rate=30:duration=8",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=44100:duration=8",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-shortest",
                    "-movflags",
                    "+faststart",
                    str(clip),
                ],
                capture_output=True,
            )
            self.assertEqual(made.returncode, 0, made.stderr.decode())
            vtt = folder / "clip.vtt"
            vtt.write_text(
                "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nHello from the test\n\n"
                "00:00:02.000 --> 00:00:04.000\nSecond cue\n",
                encoding="utf-8",
            )
            media = _Server()
            other = _Server()
            media.start()
            other.start()
            try:
                page = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Clip</title></head>
<body>
<video id="video" width="160" height="120" controls playsinline preload="auto" crossorigin="anonymous">
  <source src="/clip.mp4" type="video/mp4">
  <track kind="captions" src="/clip.vtt" srclang="en" label="English" default>
</video>
<div id="play-error"></div>
<script src="http://127.0.0.1:{other.port}/analytics.js"></script>
</body></html>
"""
                catalog = {
                    "version": "https://jsonfeed.org/version/1.1",
                    "title": "Local",
                    "items": [
                        {
                            "id": f"http://127.0.0.1:{media.port}/embed/clip",
                            "url": f"http://127.0.0.1:{media.port}/embed/clip",
                            "title": "Local clip",
                            "content_text": "",
                        }
                    ],
                }
                media.routes = {
                    "/catalog.json": ("application/feed+json", json.dumps(catalog).encode()),
                    "/embed/clip": ("text/html; charset=utf-8", page.encode()),
                    "/clip.mp4": ("video/mp4", clip.read_bytes()),
                    "/clip.vtt": ("text/vtt", vtt.read_bytes()),
                }
                other.routes = {"/analytics.js": ("text/javascript", b"")}
                report = folder / "qa.json"
                artifacts = folder / "artifacts"
                result = subprocess.run(
                    [
                        str(TV),
                        "qa",
                        f"http://127.0.0.1:{media.port}/catalog.json",
                        "--quick",
                        "--debug",
                        "--timeout",
                        "20",
                        "--report",
                        str(report),
                        "--artifacts",
                        str(artifacts),
                    ],
                    cwd=folder,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
            finally:
                media.stop()
                other.stop()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS", result.stdout)
            self.assertIn("clip", result.stdout)
            self.assertIn(QA_HEADER, result.stdout)
            saved = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(saved["results"][0]["status"], "pass")
            self.assertGreater(saved["results"][0]["duration"], 1)
            self.assertEqual(saved["results"][0]["captions"][0]["language"], "en")
            self.assertGreaterEqual(saved["results"][0]["captions"][0]["cues"], 2)
            summary = json.loads((artifacts / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["summary"]["passed"], 1)
            self.assertGreater(summary["diagnostics"]["requests"], 0)
            self.assertEqual(list(artifacts.glob("clip.json")), [])
            self.assertEqual(list(artifacts.glob("clip.html")), [])
            self.assertRegex(result.stdout, r"\[\d+/\d+\] clip  \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
            media_hits = [hit for hit in media.seen if hit[0].split("?", 1)[0] != "/favicon.ico"]
            self.assertTrue(media_hits)
            for path, header in media_hits:
                self.assertEqual(header, "1", path)
            self.assertTrue(other.seen, "the other origin was never requested")
            for _path, header in other.seen:
                self.assertNotEqual(header, "1")

    def test_a_timeout_writes_diagnostics_without_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            media = _Server()
            media.start()
            try:
                page = """<!doctype html>
<html><head><meta charset="utf-8"><title>Missing player</title></head>
<body>
<p>No video element here.</p>
<script>console.error("qa-console"); throw new Error("qa-boom");</script>
</body></html>
"""
                catalog = {
                    "version": "https://jsonfeed.org/version/1.1",
                    "title": "Local",
                    "items": [
                        {
                            "id": f"http://127.0.0.1:{media.port}/embed/DJ_03_04",
                            "url": f"http://127.0.0.1:{media.port}/embed/DJ_03_04?token=sekrit",
                            "title": "Missing",
                        }
                    ],
                }
                media.routes = {
                    "/catalog.json": ("application/feed+json", json.dumps(catalog).encode()),
                    "/embed/DJ_03_04": ("text/html; charset=utf-8", page.encode()),
                }
                artifacts = folder / "artifacts"
                result = subprocess.run(
                    [
                        str(TV),
                        "qa",
                        f"http://127.0.0.1:{media.port}/catalog.json",
                        "--timeout",
                        "2",
                        "--artifacts",
                        str(artifacts),
                    ],
                    cwd=folder,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
            finally:
                media.stop()
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("Player did not create video#video", result.stdout)
            self.assertIn("Outstanding requests:", result.stdout)
            self.assertIn("artifacts/DJ_03_04.json", result.stdout)
            self.assertIn("artifacts/DJ_03_04.html", result.stdout)
            self.assertNotIn("sekrit", result.stdout)
            saved = json.loads((artifacts / "DJ_03_04.json").read_text(encoding="utf-8"))
            html = (artifacts / "DJ_03_04.html").read_text(encoding="utf-8")
            summary = json.loads((artifacts / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["phase"], "open")
            self.assertEqual(saved["failures"], ["Player did not create video#video"])
            self.assertEqual(saved["browser"]["title"], "Missing player")
            self.assertEqual(saved["browser"]["ready_state"], "complete")
            self.assertIn("No video element here.", html)
            self.assertNotIn("sekrit", json.dumps(saved))
            self.assertNotIn("sekrit", html)
            self.assertTrue(any(item["text"] == "qa-console" for item in saved["console"]))
            self.assertTrue(any("qa-boom" in item["text"] for item in saved["exceptions"]))
            documents = [item for item in saved["requests"] if item["resource_type"] == "document"]
            self.assertEqual(len(documents), 1)
            document = documents[0]
            self.assertEqual(document["status"], 200)
            self.assertTrue(document["download_complete"])
            self.assertNotIn("sekrit", document["url"])
            self.assertEqual(summary["diagnostics"]["failures_by_phase"]["open"], 1)
            self.assertTrue((artifacts / "DJ_03_04.png").is_file())


class _Server:
    def __init__(self) -> None:
        self.routes: dict[str, tuple[str, bytes]] = {}
        self.seen: list[tuple[str, str | None]] = []
        handler = self._handler()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:  # noqa: N802
                self._serve(head=False)

            def do_HEAD(self) -> None:  # noqa: N802
                self._serve(head=True)

            def _serve(self, *, head: bool) -> None:
                path = self.path.split("?", 1)[0]
                server.seen.append((path, self.headers.get(QA_HEADER)))
                route = server.routes.get(path)
                if route is None:
                    body = b"missing"
                    self.send_response(404)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    if not head:
                        self.wfile.write(body)
                    return
                content_type, data = route
                status, start, end, chunk = _range(data, self.headers.get("Range"))
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.end_headers()
                if not head and chunk:
                    self.wfile.write(chunk)

            def log_message(self, fmt: str, *args) -> None:
                return

        return Handler

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.thread.join(timeout=5)
        self.httpd.server_close()


def _range(data: bytes, header: str | None) -> tuple[int, int, int, bytes]:
    if not header or not header.startswith("bytes="):
        end = max(0, len(data) - 1)
        return 200, 0, end, data
    spec = header.split("=", 1)[1].split(",", 1)[0].strip()
    start_text, _, end_text = spec.partition("-")
    if start_text == "":
        length = int(end_text or "0")
        start = max(0, len(data) - length)
        end = len(data) - 1
    else:
        start = int(start_text)
        end = int(end_text) if end_text else len(data) - 1
    end = min(end, len(data) - 1)
    if start >= len(data) or start > end:
        return 416, 0, 0, b""
    return 206, start, end, data[start : end + 1]


if __name__ == "__main__":
    unittest.main()
