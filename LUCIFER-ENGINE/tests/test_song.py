from __future__ import annotations

import unittest

from lucifer_engine.song import (
    extract_initial_data,
    extract_video_id,
    find_video_renderer,
    parse_duration_seconds,
    resolve_download_url,
)


class SongParsersTest(unittest.TestCase):
    def test_parse_duration(self):
        self.assertEqual(parse_duration_seconds("3:45"), 225)
        self.assertEqual(parse_duration_seconds("1:02:03"), 3723)
        self.assertEqual(parse_duration_seconds(""), 0)
        self.assertEqual(parse_duration_seconds("abc"), 0)

    def test_extract_video_id(self):
        self.assertEqual(
            extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(extract_video_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertIsNone(extract_video_id("https://example.com/nope"))


FIXTURE = (
    'window["ytInitialData"] = {"a":{"videoRenderer":'
    '{"videoId":"dQw4w9WgXcQ","title":{"runs":[{"text":"Never "},{"text":"Gonna"}]},'
    '"lengthText":{"simpleText":"3:33"}}},"b":1};'
)


class InitialDataTest(unittest.TestCase):
    def test_extract_initial_data(self):
        data = extract_initial_data(FIXTURE)
        renderer = find_video_renderer(data)
        self.assertIsNotNone(renderer)
        self.assertEqual(renderer["videoId"], "dQw4w9WgXcQ")

    def test_extract_missing_marker_raises(self):
        with self.assertRaises(ValueError):
            extract_initial_data("{}")


class ResolveChainTest(unittest.TestCase):
    def test_first_success_wins(self):
        async def run():
            async def get_json(url, params):
                return {"status": True, "downloadUrl": "https://dl.example/a.mp3", "title": "A"}

            result = await resolve_download_url(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ", get_json=get_json
            )
            self.assertEqual(result["url"], "https://dl.example/a.mp3")
            self.assertEqual(result["title"], "A")

        import asyncio

        asyncio.run(run())

    def test_fallbacks_when_primary_fails(self):
        import asyncio

        calls = []

        async def get_json(url, params):
            calls.append(url)
            if "nixhost" in url:
                raise RuntimeError("boom")
            if "apis" in url:
                return {"status": False}
            raise RuntimeError("nope")

        async def run():
            with self.assertRaises(RuntimeError):
                await resolve_download_url(
                    "https://www.youtube.com/watch?v=dQw4w9WgXcQ", get_json=get_json
                )

        asyncio.run(run())
        self.assertGreaterEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
