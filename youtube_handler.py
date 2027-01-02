import json
import re
from urllib.parse import quote
from urllib.request import Request, urlopen

from youtube_transcript_api import YouTubeTranscriptApi


def extract_video_id(url):

    patterns = [
        r"(?:youtube\.com/watch\?v=)([a-zA-Z0-9_-]{11})",
        r"(?:youtu\.be/)([a-zA-Z0-9_-]{11})",
        r"(?:youtube\.com/embed/)([a-zA-Z0-9_-]{11})",
        r"(?:youtube\.com/shorts/)([a-zA-Z0-9_-]{11})"
    ]

    for pattern in patterns:

        match = re.search(pattern, url)

        if match:
            return match.group(1)

    raise ValueError("Invalid YouTube URL.")


def format_timestamp(seconds):
    """Format seconds as MM:SS or HH:MM:SS for citation display."""
    total_seconds = max(0, int(float(seconds)))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, secs = divmod(remainder, 60)

    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def fetch_video_title(video_id):
    """Fetch a YouTube video title via the free oEmbed endpoint (no API key)."""
    fallback = f"YouTube Lecture ({video_id})"
    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    oembed_url = (
        "https://www.youtube.com/oembed?url="
        + quote(watch_url, safe="")
        + "&format=json"
    )

    try:
        req = Request(oembed_url, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=5) as response:
            data = json.loads(response.read().decode("utf-8"))
        title = str(data.get("title", "")).strip()
        return title or fallback
    except Exception:
        return fallback


def _extract_snippet_fields(snippet):
    if isinstance(snippet, dict):
        text = snippet.get("text", "")
        start = snippet.get("start", 0.0)
        duration = snippet.get("duration", 0.0)
    else:
        text = getattr(snippet, "text", "")
        start = getattr(snippet, "start", 0.0)
        duration = getattr(snippet, "duration", 0.0)

    cleaned_text = " ".join(str(text).split())
    return cleaned_text, round(max(0.0, float(start or 0.0)), 2), round(max(0.0, float(duration or 0.0)), 2)


def get_transcript(url):

    video_id = extract_video_id(url)

    try:

        api = YouTubeTranscriptApi()

        transcript = api.fetch(
            video_id,
            languages=["en", "hi"]
        )

        segments = []
        text_parts = []
        for snippet in transcript:
            cleaned_text, start, duration = _extract_snippet_fields(snippet)
            if not cleaned_text:
                continue
            segments.append({
                "text": cleaned_text,
                "start": start,
                "duration": duration
            })
            text_parts.append(cleaned_text)

        transcript_text = " ".join(text_parts)

        if not transcript_text.strip():
            raise ValueError("The video has an empty transcript.")

        title = fetch_video_title(video_id)

        return {
            "video_id": video_id,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "title": title,
            "transcript": transcript_text,
            "segments": segments,
            "language": transcript.language,
            "language_code": transcript.language_code,
            "generated": transcript.is_generated
        }

    except Exception as error:

        raise RuntimeError(
            f"Could not retrieve YouTube transcript: {error}"
        )
