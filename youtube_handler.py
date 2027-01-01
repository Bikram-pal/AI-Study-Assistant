
import re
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


def get_transcript(url):

    video_id = extract_video_id(url)

    try:

        api = YouTubeTranscriptApi()

        transcript = api.fetch(
            video_id,
            languages=["en", "hi"]
        )

        transcript_text = " ".join(
            snippet.text for snippet in transcript
        )

        if not transcript_text.strip():
            raise ValueError("The video has an empty transcript.")

        return {
            "video_id": video_id,
            "transcript": transcript_text,
            "language": transcript.language,
            "language_code": transcript.language_code,
            "generated": transcript.is_generated
        }

    except Exception as error:

        raise RuntimeError(
            f"Could not retrieve YouTube transcript: {error}"
        )
