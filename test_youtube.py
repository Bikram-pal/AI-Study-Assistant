
from youtube_handler import get_transcript

url = input("Paste YouTube video URL: ")

try:

    result = get_transcript(url)

    print("\nTRANSCRIPT SUCCESSFULLY RETRIEVED!")
    print("Video ID:", result["video_id"])
    print("Language:", result["language"])
    print("Generated captions:", result["generated"])

    print("\nTRANSCRIPT PREVIEW:\n")
    print(result["transcript"][:2000])

except Exception as error:

    print("\nERROR:")
    print(error)
