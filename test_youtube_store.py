
from youtube_handler import get_transcript
from youtube_store import YouTubeStore

url = input("Paste YouTube URL: ")

try:

    # Extract transcript.
    video = get_transcript(url)

    transcript = video["transcript"]
    video_id = video["video_id"]

    # Create retrieval engine.
    store = YouTubeStore()

    count = store.add_transcript(
        transcript,
        video_id
    )

    print("\nTranscript indexed successfully!")
    print("Video ID:", video_id)
    print("Total chunks:", count)

    # Test semantic retrieval.
    question = input(
        "\nAsk a question about the lecture: "
    )

    results = store.search(
        question,
        top_k=3
    )

    print("\nRETRIEVED LECTURE CONTENT:\n")

    for i, item in enumerate(results, start=1):

        print(f"\n--- Result {i} ---")
        print("Relevance:", round(item["score"], 3))
        print(item["text"])

except Exception as error:

    print("\nERROR:", error)
